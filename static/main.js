// simple frontend: fetch + render + polling
const urlInput = document.getElementById('url');
const extractBtn = document.getElementById('extractBtn');
const pasteBtn = document.getElementById('pasteBtn');
const listDiv = document.getElementById('list');
const statusDiv = document.getElementById('status');
const selectAllBtn = document.getElementById('selectAll');
const deselectAllBtn = document.getElementById('deselectAll');
const downloadBtn = document.getElementById('downloadBtn');
const tasksPre = document.getElementById('tasksPre');
const copyBtn = document.getElementById('copyUrls');
const saveBtn = document.getElementById('saveUrls');
const exportCsvBtn = document.getElementById('exportCsv');
const stopSelBtn = document.getElementById('stopSelBtn');
const stopAllBtn = document.getElementById('stopAllBtn');

let videos = []; // {url, title, meta}
let checkboxes = [];

pasteBtn.addEventListener('click', async () => {
  try {
    const text = await navigator.clipboard.readText();
    urlInput.value = text;
    setStatus("Collé depuis le presse-papier.");
  } catch(e) {
    setStatus("Impossible de lire le presse-papier.");
  }
});

function setStatus(s) { statusDiv.textContent = s; }

extractBtn.addEventListener('click', async () => {
  const url = urlInput.value.trim();
  if (!url) { alert("Entrez une URL"); return; }
  setStatus("Extraction...");
  const resp = await fetch('/api/extract', {method:'POST',headers:{'content-type':'application/json'}, body: JSON.stringify({url})});
  const data = await resp.json();
  if (data.error) { setStatus("Erreur: " + data.error); return; }
  videos = data.videos;
  renderList();
  setStatus(`${videos.length} éléments extraits. Récupération des métadonnées en cours...`);
  // fetch metadata for each item (non-blocking)
  videos.forEach(async (v, idx) => {
    try {
      const r = await fetch('/api/meta', {method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify({url: v.url})});
      const j = await r.json();
      if (!j.error && j.meta) {
        v.meta = j.meta;
        updateRow(idx);
      }
    } catch(e) {}
  });
});

function renderList() {
  listDiv.innerHTML = '';
  checkboxes = [];
  videos.forEach((v, idx) => {
    const card = document.createElement('div');
    card.className = 'card mb-2 p-2 d-flex flex-row align-items-center';
    const chk = document.createElement('input');
    chk.type = 'checkbox';
    chk.className = 'form-check-input me-2';
    card.appendChild(chk);
    checkboxes.push(chk);

    const img = document.createElement('img');
    img.className = 'thumb me-3';
    img.src = '';
    img.alt = '...';
    card.appendChild(img);

    const txt = document.createElement('div');
    txt.style.flex = '1';
    const title = document.createElement('div');
    title.innerText = `${idx+1}. ${v.title || 'Sans titre'}`;
    title.style.fontWeight = '600';
    title.style.marginBottom = '6px';
    txt.appendChild(title);
    const dur = document.createElement('div');
    dur.className = 'small-muted';
    dur.innerText = v.meta && v.meta.duration ? `Durée: ${v.meta.duration}` : 'Durée: ...';
    txt.appendChild(dur);
    card.appendChild(txt);

    // click thumbnail open
    img.addEventListener('dblclick', () => window.open(v.url, '_blank'));
    title.addEventListener('dblclick', () => window.open(v.url, '_blank'));

    listDiv.appendChild(card);

    // if meta thumbnail present load via proxy
    if (v.meta && v.meta.thumbnail) {
      img.src = `/api/thumbnail?url=${encodeURIComponent(v.meta.thumbnail)}`;
    } else {
      img.src = ''; // placeholder
    }

    // store references for update
    v._row = { img, title, dur, card };
  });
}

function updateRow(idx) {
  const v = videos[idx];
  if (!v || !v._row) return;
  const r = v._row;
  if (v.meta) {
    r.title.innerText = `${idx+1}. ${v.meta.title || v.title}`;
    r.dur.innerText = `Durée: ${v.meta.duration || 'N/A'}`;
    if (v.meta.thumbnail) {
      r.img.src = `/api/thumbnail?url=${encodeURIComponent(v.meta.thumbnail)}`;
    }
  }
}

selectAllBtn.addEventListener('click', () => checkboxes.forEach(c => c.checked = true));
deselectAllBtn.addEventListener('click', () => checkboxes.forEach(c => c.checked = false));

copyBtn.addEventListener('click', async () => {
  const sel = videos.filter((_,i)=>checkboxes[i].checked).map(v=>v.url);
  if (!sel.length) { alert("Aucune sélection"); return; }
  await navigator.clipboard.writeText(sel.join('\n'));
  setStatus(`${sel.length} URLs copiées`);
});

saveBtn.addEventListener('click', () => {
  const sel = videos.filter((_,i)=>checkboxes[i].checked).map(v=>v.url);
  if (!sel.length) { alert("Aucune sélection"); return; }
  const blob = new Blob([sel.join('\n')], {type:'text/plain;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = 'urls.txt'; a.click();
  URL.revokeObjectURL(url);
});

exportCsvBtn.addEventListener('click', () => {
  if (!videos.length) { alert("Rien à exporter"); return; }
  const rows = [['index','url','title','duration']];
  videos.forEach((v,i) => rows.push([i+1, v.url, v.meta && v.meta.title || v.title, v.meta && v.meta.duration || 'N/A']));
  const csv = rows.map(r => r.map(c => `"${String(c).replace(/"/g,'""')}"`).join(',')).join('\n');
  const blob = new Blob([csv], {type:'text/csv;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a'); a.href = url; a.download = 'videos.csv'; a.click();
  URL.revokeObjectURL(url);
});

downloadBtn.addEventListener('click', async () => {
  const selUrls = videos.filter((_,i)=>checkboxes[i].checked).map(v=>v.url);
  if (!selUrls.length) {
    // fallback: index filter not implemented here - ask user to check items
    alert("Cochez des vidéos à télécharger");
    return;
  }
  const type = document.getElementById('type').value;
  const container = document.getElementById('container').value;
  setStatus("Soumission des tâches de téléchargement...");
  const resp = await fetch('/api/download', {method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify({urls: selUrls, type, container})});
  const j = await resp.json();
  if (j.task_ids) {
    setStatus(`Tâches démarrées: ${j.task_ids.length}`);
  } else {
    setStatus("Erreur lors du démarrage");
  }
});

async function pollTasks() {
  try {
    const r = await fetch('/api/status');
    const j = await r.json();
    let out = '';
    for (const [tid, info] of Object.entries(j)) {
      out += `ID: ${tid}\n`;
      out += `URL: ${info.url}\n`;
      out += `Status: ${info.status}\n`;
      if (info.result) out += `Progress: ${info.result}\n`;
      out += '\n';
    }
    tasksPre.textContent = out;
  } catch(e) {
    tasksPre.textContent = "Erreur lors de la récupération du statut.";
  }
  setTimeout(pollTasks, 2000);
}
pollTasks();

stopSelBtn.addEventListener('click', async () => {
  // get running tasks and try to stop those related to selected urls
  const resp = await fetch('/api/status'); const j = await resp.json();
  const selectedUrls = videos.filter((_,i)=>checkboxes[i].checked).map(v=>v.url);
  const toStop = Object.entries(j).filter(([tid, info]) => selectedUrls.includes(info.url)).map(([tid])=>tid);
  if (!toStop.length) { alert("Aucune tâche correspondante trouvée"); return; }
  await fetch('/api/stop', {method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify({task_ids: toStop})});
  setStatus(`Signal d'arrêt envoyé à ${toStop.length} tâche(s).`);
});

stopAllBtn.addEventListener('click', async () => {
  await fetch('/api/stop', {method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify({})});
  setStatus("Signal d'arrêt envoyé à toutes les tâches.");
});

