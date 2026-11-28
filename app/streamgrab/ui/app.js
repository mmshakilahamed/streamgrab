const token = document.querySelector('meta[name="streamgrab-token"]').content;
const $ = (id) => document.getElementById(id);
const rows = new Map();

async function api(path, body) {
  const res = await fetch('/api/' + path, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { 'X-StreamGrab-Token': token, 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function show(message) {
  $('message').textContent = message || '';
  $('message').hidden = !message;
}
const run = (promise) => promise.then(() => { show(''); return refresh(); }).catch((e) => show(e.message));

function bytes(n) {
  if (!n) return '';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i ? 1 : 0)} ${units[i]}`;
}
function duration(s) {
  s = Math.round(s);
  return s >= 3600 ? `${Math.floor(s / 3600)}h ${Math.floor(s / 60) % 60}m`
    : s >= 60 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${s}s`;
}
function describe(d) {
  if (d.status === 'error') return d.error;
  if (d.status === 'completed') return `Completed · ${bytes(d.total)}`;
  const parts = [{ queued: 'Waiting', paused: 'Paused', processing: 'Processing', downloading: 'Downloading' }[d.status]];
  if (d.percent != null) parts.push(`${d.percent.toFixed(1)}%`);
  if (d.downloaded) parts.push(bytes(d.downloaded) + (d.total ? ` of ${bytes(d.total)}` : ''));
  if (d.speed) parts.push(`${bytes(d.speed)}/s`);
  if (d.eta) parts.push(`${duration(d.eta)} left`);
  if (d.note && d.status !== 'paused') parts.push(d.note);
  return parts.join(' · ');
}

function element(tag, className, parent) {
  const el = document.createElement(tag);
  el.className = className;
  if (parent) parent.append(el);
  return el;
}

function makeRow() {
  const li = element('li', '');
  const top = element('div', 'top', li);
  const info = element('div', 'info', top);
  const row = { li, title: element('div', 'title', info), url: element('div', 'url', info) };
  row.actions = element('div', 'actions', top);
  row.fill = element('div', 'fill', element('div', 'bar', li));
  row.status = element('div', 'status', li);
  return row;
}

function setActions(row, d) {
  if (row.state === d.status) return; // rebuilding every second would swallow clicks
  row.state = d.status;
  const buttons = [];
  const act = (label, name) => buttons.push([label, () => run(api(`downloads/${d.id}/${name}`, {}))]);
  if (['queued', 'downloading', 'processing'].includes(d.status)) act('Pause', 'pause');
  if (d.status === 'paused') act('Resume', 'resume');
  if (d.status === 'error') act('Retry', 'resume');
  if (d.status === 'completed') {
    buttons.push(['Show file', () => run(api('open-folder', { id: d.id }))]);
    act('Clear', 'remove');
  } else {
    act('Delete', 'remove');
  }
  row.actions.replaceChildren(...buttons.map(([label, onClick]) => {
    const b = document.createElement('button');
    b.textContent = label;
    b.onclick = onClick;
    return b;
  }));
}

async function refresh() {
  const { downloads } = await api('downloads');
  const seen = new Set();
  downloads.forEach((d, index) => {
    seen.add(d.id);
    let row = rows.get(d.id);
    if (!row) rows.set(d.id, (row = makeRow()));
    row.li.className = d.status;
    if (row.title.textContent !== d.title) { // rewriting it would reset the scroll position
      row.title.textContent = row.title.title = d.title;
    }
    row.url.textContent = row.url.title = d.url;
    row.fill.style.width = `${d.percent || 0}%`;
    row.status.textContent = describe(d);
    setActions(row, d);
    if ($('list').children[index] !== row.li) $('list').insertBefore(row.li, $('list').children[index] || null);
  });
  for (const [id, row] of rows) if (!seen.has(id)) { row.li.remove(); rows.delete(id); }
  $('empty').hidden = downloads.length > 0;
}

$('add').onsubmit = (e) => {
  e.preventDefault();
  run(api('downloads', { url: $('url').value, quality: $('quality').value }).then(() => { $('url').value = ''; }));
};
$('folder').onclick = () => run(api('open-folder', {}));

function fillSettings(s) {
  const f = $('settings').elements;
  f.download_dir.value = s.download_dir;
  f.max_concurrent.value = s.max_concurrent;
  f.connections.value = s.connections;
  f.prefer_mp4.checked = s.prefer_mp4;
  $('tools').textContent = `ffmpeg: ${s.ffmpeg ? 'ready' : 'missing'} · JavaScript runtime: ${s.deno ? 'ready' : 'missing'}`;
}
$('settings-toggle').onclick = () => {
  $('settings').hidden = !$('settings').hidden;
  if (!$('settings').hidden) api('settings').then(fillSettings).catch((e) => show(e.message));
};
$('settings').onsubmit = (e) => {
  e.preventDefault();
  const f = $('settings').elements;
  run(api('settings', {
    download_dir: f.download_dir.value, max_concurrent: f.max_concurrent.value,
    connections: f.connections.value, prefer_mp4: f.prefer_mp4.checked,
  }).then((s) => { fillSettings(s); $('settings').hidden = true; }));
};

let offline = false;
async function poll() {
  try {
    await refresh();
    if (offline) location.reload();
  } catch (e) {
    offline = true;
    show('StreamGrab is not responding. Make sure the app is still running.');
  }
  setTimeout(poll, 1000);
}
poll();
