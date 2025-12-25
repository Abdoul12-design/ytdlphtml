import os
import io
import re
import uuid
import time
import threading
import requests
from concurrent.futures import ThreadPoolExecutor
from flask import Flask, render_template, request, jsonify, send_file, abort
import yt_dlp

# ---------------- Config ----------------
DOWNLOAD_FOLDER = os.path.abspath("downloads")
os.makedirs(DOWNLOAD_FOLDER, exist_ok=True)

app = Flask(__name__, static_folder="static", template_folder="templates")
executor = ThreadPoolExecutor(max_workers=3)
tasks_lock = threading.Lock()
tasks = {}  # task_id -> {future, cancel_event, url, status, result_msg}


# ------------- Utilities (copied/adapted) --------------
def extract_playlist(playlist_url):
    ydl_opts = {"extract_flat": True, "quiet": True, "skip_download": True}
    videos = []
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(playlist_url, download=False)
        if not info:
            return videos
        if "entries" not in info:
            vid_id = info.get("id")
            url = info.get("webpage_url") or f"https://www.youtube.com/watch?v={vid_id}"
            title = info.get("title", "Sans titre")
            videos.append({"url": url, "title": title})
            return videos
        for entry in info.get("entries", []):
            if not entry:
                continue
            video_url = (
                entry.get("url")
                or entry.get("webpage_url")
                or (
                    f"https://www.youtube.com/watch?v={entry.get('id')}"
                    if entry.get("id")
                    else None
                )
            )
            title = entry.get("title", entry.get("id", "Sans titre"))
            if video_url:
                videos.append({"url": video_url, "title": title})
    return videos


def fetch_metadata(url):
    ydl_opts = {"quiet": True, "skip_download": True}
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
    duration = info.get("duration") or 0

    def fmt_dur(s):
        try:
            s = int(s)
            h = s // 3600
            m = (s % 3600) // 60
            sec = s % 60
            if h:
                return f"{h:d}:{m:02d}:{sec:02d}"
            return f"{m:d}:{sec:02d}"
        except:
            return "N/A"

    thumbnail = info.get("thumbnail")
    title = info.get("title", "Sans titre")
    return {"duration": fmt_dur(duration), "thumbnail": thumbnail, "title": title}


def parse_index_spec(spec, max_n):
    if not spec:
        return list(range(max_n))
    spec = spec.strip()
    selected = set()
    parts = spec.split(",")
    for p in parts:
        p = p.strip()
        if not p:
            continue
        m = re.match(r"^(\d+)-(\d+)$", p)
        if m:
            a = int(m.group(1))
            b = int(m.group(2))
            if a > b:
                a, b = b, a
            for i in range(a - 1, min(b, max_n)):
                if 0 <= i < max_n:
                    selected.add(i)
        else:
            if p.isdigit():
                i = int(p) - 1
                if 0 <= i < max_n:
                    selected.add(i)
    if not selected and spec:
        return list(range(max_n))
    return sorted(selected)


# ------------- yt-dlp download worker --------------
def build_ydl_opts(type_label, container, outdir):
    opts = {
        "outtmpl": os.path.join(outdir, "%(title)s-%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    label = type_label.lower()
    if "audio only" in label:
        opts["format"] = "bestaudio"
        if "mp3" in label:
            opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ]
        elif "m4a" in label:
            opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "m4a",
                }
            ]
        elif "opus" in label:
            opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "opus",
                }
            ]
    else:
        if "bestvideo+bestaudio" in label:
            opts["format"] = "bestvideo+bestaudio/best"
        elif "1080" in label:
            opts["format"] = "bestvideo[height<=1080]+bestaudio/best"
        elif "720" in label:
            opts["format"] = "bestvideo[height<=720]+bestaudio/best"
        elif "480" in label:
            opts["format"] = "bestvideo[height<=480]+bestaudio/best"
        elif "360" in label:
            opts["format"] = "bestvideo[height<=360]+bestaudio/best"
        else:
            opts["format"] = "best"
        if container and container != "mp4":
            opts["merge_output_format"] = container
    return opts


def download_task_fn(task_id, url, type_label, container, cancel_event):
    def progress_hook(d):
        if cancel_event.is_set():
            raise yt_dlp.utils.DownloadError("Cancelled by user")
        with tasks_lock:
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes", 0)
                percent = (downloaded / total * 100) if total else 0
                speed = d.get("speed", 0)
                eta = d.get("eta", "?")
                tasks[task_id]["status"] = f"downloading {percent:.1f}%"
                tasks[task_id][
                    "result_msg"
                ] = f"{percent:.1f}% - {speed/1024:.1f} KB/s - ETA {eta}s"
            elif d["status"] == "finished":
                tasks[task_id]["status"] = "processing"
                tasks[task_id]["result_msg"] = "Post-traitement en cours..."

    outdir = DOWNLOAD_FOLDER
    opts = build_ydl_opts(type_label, container, outdir)
    opts["progress_hooks"] = [progress_hook]

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        with tasks_lock:
            tasks[task_id]["status"] = "done"
            tasks[task_id]["result_msg"] = "Téléchargement terminé ✅"
    except Exception as e:
        with tasks_lock:
            tasks[task_id]["status"] = "error"
            tasks[task_id]["result_msg"] = str(e)


# --------------- Flask routes ----------------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/extract", methods=["POST"])
def api_extract():
    data = request.get_json() or {}
    url = data.get("url")
    if not url:
        return jsonify({"error": "Missing url"}), 400
    try:
        videos = extract_playlist(url)
        # for speed, return items with url and title. Client can request metadata individually
        return jsonify({"videos": videos})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/meta", methods=["POST"])
def api_meta():
    data = request.get_json() or {}
    url = data.get("url")
    if not url:
        return jsonify({"error": "Missing url"}), 400
    try:
        meta = fetch_metadata(url)
        return jsonify({"meta": meta})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/thumbnail")
def api_thumbnail():
    """Proxy thumbnail to avoid CORS and hotlink issues."""
    thumb = request.args.get("url")
    if not thumb:
        return abort(400)
    try:
        r = requests.get(thumb, stream=True, timeout=8)
        r.raise_for_status()
        return send_file(
            io.BytesIO(r.content), mimetype=r.headers.get("Content-Type", "image/jpeg")
        )
    except Exception:
        return abort(404)


@app.route("/api/download", methods=["POST"])
def api_download():
    data = request.get_json() or {}
    urls = data.get("urls", [])
    type_label = data.get("type", "video+audio (best)")
    container = data.get("container", "mp4")
    if not urls:
        return jsonify({"error": "No urls"}), 400

    created = []
    for url in urls:
        task_id = str(uuid.uuid4())
        cancel_event = threading.Event()
        with tasks_lock:
            tasks[task_id] = {
                "future": None,
                "cancel_event": cancel_event,
                "url": url,
                "status": "queued",
                "result_msg": None,
            }
        fut = executor.submit(
            download_task_fn, task_id, url, type_label, container, cancel_event
        )
        with tasks_lock:
            tasks[task_id]["future"] = fut
            tasks[task_id]["status"] = "running"
        created.append(task_id)
    return jsonify({"task_ids": created})


@app.route("/api/status")
def api_status():
    with tasks_lock:
        out = {
            tid: {
                "url": info["url"],
                "status": info["status"],
                "result": info.get("result_msg"),
            }
            for tid, info in tasks.items()
        }
    return jsonify(out)


@app.route("/api/stop", methods=["POST"])
def api_stop():
    data = request.get_json() or {}
    tids = data.get("task_ids")
    stopped = []
    if not tids:
        # stop all
        with tasks_lock:
            tids = list(tasks.keys())
    for tid in tids:
        with tasks_lock:
            info = tasks.get(tid)
            if info and info["cancel_event"]:
                info["cancel_event"].set()
                info["status"] = "stopping"
                stopped.append(tid)
    return jsonify({"stopped": stopped})


# ---------------- Run ----------------
if __name__ == "__main__":
    # run on localhost only by default
    print("Starting server on http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=True)
