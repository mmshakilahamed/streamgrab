// Detects media requests per tab and talks to the StreamGrab desktop app.
const api = globalThis.browser ?? globalThis.chrome;
const APP = 'http://127.0.0.1:9614';
const MIN_FILE = 500 * 1024; // ignore tiny clips, UI sounds and the like
const MAX_ITEMS = 40;
// Sites the desktop app knows well: the page address works better than a raw stream.
const KNOWN_SITES = /(^|\.)(youtube\.com|youtu\.be|vimeo\.com|dailymotion\.com|twitch\.tv|twitter\.com|x\.com|reddit\.com|facebook\.com|instagram\.com|tiktok\.com|bilibili\.com|soundcloud\.com|streamable\.com|ted\.com)$/i;

// ---- per-tab store (survives the background page being suspended) ------------
let chain = Promise.resolve();
const key = (tabId) => `tab:${tabId}`;
async function readTab(tabId) {
  return (await api.storage.session.get(key(tabId)))[key(tabId)] ?? { items: [] };
}
function updateTab(tabId, change) {
  chain = chain.then(async () => {
    const data = await readTab(tabId);
    const next = change(data);
    if (next === false) return;
    await api.storage.session.set({ [key(tabId)]: data });
    const count = visible(data.items).length;
    await api.action.setBadgeText({ tabId, text: count ? String(count) : '' });
    await api.action.setBadgeBackgroundColor({ tabId, color: '#1f6feb' });
  }).catch(() => {}); // the tab may have closed meanwhile
  return chain;
}
// Hide the single-quality playlists that a master playlist already covers.
function visible(items) {
  const covered = new Set(items.flatMap((i) => i.variants ?? []));
  return items.filter((i) => !covered.has(i.url));
}

// ---- detection ----------------------------------------------------------------
function classify(url, mime, size) {
  let u;
  try { u = new URL(url); } catch { return null; }
  // YouTube serves fragments that are useless on their own; the page link is used.
  if (u.hostname.endsWith('googlevideo.com') || u.origin === APP) return null;
  const path = u.pathname.toLowerCase();
  const file = path.split('/').pop();
  if (mime.includes('mpegurl') || path.endsWith('.m3u8')) return mime.includes('text/html') ? null : 'hls';
  if (mime.includes('dash+xml') || path.endsWith('.mpd')) return mime.includes('text/html') ? null : 'dash';
  if (mime.includes('text/html') || mime === 'video/mp2t' || mime === 'video/iso.segment') return null;
  if (/\.(ts|m4s|cmfv|cmfa|aac|vtt)$/.test(file)) return null;
  if (/(^|[_.-])(seg|segment|chunk|frag|fragment|init)([_.-]?\d+)?([_.-]|$)/.test(file)) return null;
  if (/[?&](range|bytes)=\d+-\d+/.test(u.search)) return null;
  if (size && size < MIN_FILE) return null;
  if (mime.startsWith('video/') || /\.(mp4|webm|mkv|mov|m4v|flv)$/.test(file)) return 'video';
  if (mime.startsWith('audio/') || /\.(mp3|m4a|ogg|opus|flac)$/.test(file)) return 'audio';
  return null;
}

const FILTER = { urls: ['http://*/*', 'https://*/*'], types: ['media', 'xmlhttprequest', 'object', 'other'] };
const sent = new Map(); // requestId -> headers the browser sent
// Chrome only reveals Referer and Origin with 'extraHeaders'; Firefox rejects that word.
const extra = api.webRequest.OnSendHeadersOptions?.EXTRA_HEADERS ? ['extraHeaders'] : [];

api.webRequest.onSendHeaders.addListener((d) => {
  const headers = {};
  for (const h of d.requestHeaders ?? []) {
    const name = h.name.toLowerCase();
    if (name === 'referer') headers.Referer = h.value;
    if (name === 'origin') headers.Origin = h.value;
    if (name === 'user-agent') headers['User-Agent'] = h.value;
  }
  sent.set(d.requestId, headers);
  if (sent.size > 500) sent.delete(sent.keys().next().value);
}, FILTER, ['requestHeaders', ...extra]);

api.webRequest.onErrorOccurred.addListener((d) => sent.delete(d.requestId), FILTER);

api.webRequest.onHeadersReceived.addListener((d) => {
  if (d.statusCode >= 300 && d.statusCode < 400) return; // wait for the redirect target
  const headers = sent.get(d.requestId) ?? {};
  sent.delete(d.requestId);
  if (d.tabId < 0 || ![200, 206, 304].includes(d.statusCode)) return;
  const get = (n) => d.responseHeaders?.find((h) => h.name.toLowerCase() === n)?.value ?? '';
  const mime = get('content-type').split(';')[0].trim().toLowerCase();
  const total = /\/(\d+)\s*$/.exec(get('content-range'))?.[1]
    ?? (d.statusCode === 200 ? get('content-length') : '');
  const size = Number(total) || null;
  const kind = classify(d.url, mime, size);
  if (!kind) return;
  const item = { id: `${d.requestId}-${Date.now()}`, url: d.url, kind, size, headers, time: Date.now() };
  let isNew = false;
  updateTab(d.tabId, (data) => {
    const samePlace = (a) => (kind === 'video' || kind === 'audio'
      ? a.split('?')[0] === d.url.split('?')[0] : a === d.url);
    const old = data.items.find((i) => samePlace(i.url));
    if (old) {
      // Keep the freshest signed address.
      Object.assign(old, { url: d.url, headers, size: size ?? old.size });
      return;
    }
    isNew = true;
    data.items.push(item);
    if (data.items.length > MAX_ITEMS) {
      const drop = data.items.findIndex((i) => i.kind === 'video' || i.kind === 'audio');
      data.items.splice(Math.max(drop, 0), 1);
    }
  }).then(() => { if (isNew && kind === 'hls') inspectPlaylist(d.tabId, item); });
}, FILTER, ['responseHeaders']);

// Read an HLS playlist to learn whether it is the master, live, or DRM protected.
async function inspectPlaylist(tabId, item) {
  let text;
  try {
    const res = await fetch(item.url, { credentials: 'include', signal: AbortSignal.timeout(8000) });
    text = await res.text();
  } catch { return; }
  if (!text.startsWith('#EXTM3U')) return;
  const info = {};
  const absolute = (ref) => { try { return new URL(ref, item.url).href; } catch { return null; } };
  const lines = text.split(/\r?\n/);
  if (text.includes('#EXT-X-STREAM-INF')) {
    info.variants = [];
    lines.forEach((line, i) => {
      if (line.startsWith('#EXT-X-STREAM-INF')) {
        const next = lines.slice(i + 1).find((l) => l && !l.startsWith('#'));
        if (next) info.variants.push(absolute(next.trim()));
        const height = Number(/RESOLUTION=\d+x(\d+)/.exec(line)?.[1]) || 0;
        if (height > (info.height ?? 0)) info.height = height;
      }
      const uri = /^#EXT-X-(?:MEDIA|I-FRAME-STREAM-INF):.*URI="([^"]+)"/.exec(line)?.[1];
      if (uri) info.variants.push(absolute(uri));
    });
  } else {
    info.live = !text.includes('#EXT-X-ENDLIST');
    info.duration = [...text.matchAll(/#EXTINF:([\d.]+)/g)].reduce((s, m) => s + Number(m[1]), 0);
  }
  info.drm = /#EXT-X-(SESSION-)?KEY:.*(METHOD=SAMPLE-AES|skd:\/\/|com\.apple\.streamingkeydelivery|com\.microsoft\.playready|urn:uuid:edef8ba9)/i.test(text);
  await updateTab(tabId, (data) => {
    const found = data.items.find((i) => i.id === item.id);
    if (!found) return false;
    Object.assign(found, info);
  });
}

// A new page in the tab starts with an empty list.
api.webRequest.onBeforeRequest.addListener((d) => {
  if (d.tabId >= 0 && d.frameId === 0) updateTab(d.tabId, (data) => { data.items = []; data.page = d.url.split('#')[0]; });
}, { urls: ['http://*/*', 'https://*/*'], types: ['main_frame'] });

// Single-page sites change the address without loading a new page.
api.tabs.onUpdated.addListener((tabId, change) => {
  if (!change.url) return;
  const page = change.url.split('#')[0];
  const cutoff = Date.now() - 2500;
  updateTab(tabId, (data) => {
    if (data.page && data.page !== page) data.items = data.items.filter((i) => i.time > cutoff);
    data.page = page;
  });
});
api.tabs.onRemoved.addListener((tabId) => {
  chain = chain.then(() => api.storage.session.remove(key(tabId)));
});

// ---- desktop app --------------------------------------------------------------
async function callApp(path, body) {
  const { token } = await api.storage.local.get('token');
  let res;
  try {
    res = await fetch(APP + path, {
      method: body ? 'POST' : 'GET',
      headers: { 'Content-Type': 'application/json', 'X-StreamGrab-Token': token ?? '' },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error('The StreamGrab app is not running. Start it, then try again.');
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) throw new Error('Not connected yet. Click “Open StreamGrab” in the extension menu once.');
  if (!res.ok) throw new Error(data.error || `The app answered ${res.status}.`);
  return data;
}

const isWeb = (url) => /^https?:\/\//i.test(url ?? '');
const cleanTitle = (title) => (title ?? '').replace(/^\(\d+\+?\)\s*/, '')
  .replace(/\s+[-|–]\s+(YouTube|Vimeo|Dailymotion)$/i, '').trim();
const fileName = (url) => {
  const u = new URL(url);
  const name = u.pathname.split('/').filter(Boolean).pop() ?? u.hostname;
  try { return decodeURIComponent(name); } catch { return name; }
};
const sizeText = (n) => (n ? (n > 1e9 ? `${(n / 2 ** 30).toFixed(1)} GB` : `${(n / 2 ** 20).toFixed(1)} MB`) : '');

// Everything that can be downloaded from this tab, most likely candidate first.
async function listChoices(tabId, context) {
  const tab = await api.tabs.get(tabId);
  await chain;
  const { items } = await readTab(tabId);
  const choices = [];
  const add = (choice) => {
    if (isWeb(choice.url) && !choices.some((c) => c.url === choice.url)) choices.push(choice);
  };
  const shown = visible(items).sort((a, b) =>
    // master playlists first, then manifests, then plain files (largest first)
    (b.variants ? 3 : b.kind === 'hls' || b.kind === 'dash' ? 2 : 1)
    - (a.variants ? 3 : a.kind === 'hls' || a.kind === 'dash' ? 2 : 1)
    || (b.size ?? 0) - (a.size ?? 0) || b.time - a.time);
  const known = isWeb(tab.url) && KNOWN_SITES.test(new URL(tab.url).hostname);
  const page = { source: 'page', url: tab.url, label: 'Video on this page', detail: 'Uses the page address' };
  if (isWeb(context.linkUrl)) add({ source: 'page', url: context.linkUrl, label: 'This post’s video', detail: 'Uses the post address' });
  if (isWeb(context.videoSrc)) {
    add({ source: 'src', url: context.videoSrc, frameUrl: context.frameUrl, label: 'The video that is playing', detail: fileName(context.videoSrc) });
  }
  if (known) add(page);
  // On known sites raw streams are mostly adverts and previews, so the page entry wins.
  for (const item of shown) {
    const type = { hls: 'HLS stream', dash: 'DASH stream', video: 'Video file', audio: 'Audio file' }[item.kind];
    const isFile = item.kind === 'video' || item.kind === 'audio'; // a playlist's size means nothing
    const detail = [item.height && `up to ${item.height}p`, isFile && sizeText(item.size),
      item.live && 'live', item.drm && 'DRM protected', fileName(item.url)].filter(Boolean).join(' · ');
    add({ source: 'item', url: item.url, label: type, detail, drm: item.drm });
  }
  if (isWeb(tab.url)) add(page);
  if (isWeb(context.frameUrl) && context.frameUrl !== tab.url) {
    add({ source: 'page', url: context.frameUrl, label: 'Embedded player', detail: new URL(context.frameUrl).hostname });
  }
  return choices.slice(0, 15);
}

async function buildRequest(tabId, choice) {
  if (!isWeb(choice?.url)) throw new Error('This address cannot be downloaded.');
  const tab = await api.tabs.get(tabId);
  const item = (await readTab(tabId)).items.find((i) => i.url === choice.url);
  const kind = item ? (item.kind === 'hls' || item.kind === 'dash' ? 'stream' : 'file')
    : choice.source === 'src' ? 'auto' : 'page';
  let headers = item?.headers ?? { 'User-Agent': navigator.userAgent };
  const referrer = choice.frameUrl ?? tab.url;
  if (!item && choice.source === 'src' && isWeb(referrer)) {
    headers = { ...headers, Referer: `${new URL(referrer).origin}/` };
  }
  const request = { url: choice.url, kind, headers };
  if (kind !== 'page') request.title = cleanTitle(tab.title);
  const { sendCookies } = await api.storage.local.get('sendCookies');
  if (sendCookies) {
    const found = new Map();
    const store = tab.cookieStoreId ? { storeId: tab.cookieStoreId } : {};
    for (const url of new Set([choice.url, ...(kind === 'page' ? [] : [tab.url])])) {
      if (!isWeb(url)) continue;
      for (const c of await api.cookies.getAll({ url, ...store })) {
        found.set(`${c.domain}|${c.path}|${c.name}`, c);
      }
    }
    request.cookies = [...found.values()];
  }
  return request;
}

async function handle(message, sender) {
  const tabId = sender.tab && !sender.url?.startsWith(api.runtime.getURL('')) ? sender.tab.id : message.tabId;
  switch (message.type) {
    case 'pair': {
      // Only the dashboard itself may hand us the key.
      if (!sender.url?.startsWith(`${APP}/`) || sender.frameId !== 0) throw new Error('Refused.');
      await api.storage.local.set({ token: message.token });
      return {};
    }
    case 'list': return { choices: await listChoices(tabId, message.context ?? {}) };
    case 'probe': return { info: await callApp('/api/probe', await buildRequest(tabId, message.choice)) };
    case 'download': {
      const request = await buildRequest(tabId, message.choice);
      await callApp('/api/downloads', { ...request, quality: message.quality });
      return {};
    }
    case 'status': await callApp('/api/downloads'); return {};
    case 'dlInfo': {
      const rec = (await api.storage.session.get(dkey(message.id)))[dkey(message.id)];
      if (!rec) throw new Error('This download was already handled.');
      const { sendCookies } = await api.storage.local.get('sendCookies');
      return { info: { name: rec.name, size: rec.size, host: new URL(rec.url).hostname, sendCookies: Boolean(sendCookies) } };
    }
    case 'dlDecision': {
      const rec = (await api.storage.session.get(dkey(message.id)))[dkey(message.id)];
      if (!rec) return {};
      await api.storage.session.remove([dkey(message.id), `win:${rec.windowId}`]);
      if (message.choice === 'app') {
        await api.storage.local.set({ sendCookies: Boolean(message.cookies) });
        handoff(rec, Boolean(message.cookies));
      } else {
        await resume(rec.id);
      }
      return {};
    }
    case 'openDashboard': await api.tabs.create({ url: `${APP}/` }); return {};
    default: throw new Error('Unknown request.');
  }
}

api.runtime.onMessage.addListener((message, sender, reply) => {
  handle(message, sender).then((data) => reply({ ok: true, ...data }),
    (error) => reply({ ok: false, error: error.message }));
  return true;
});

// ---- right-click menu ---------------------------------------------------------
api.runtime.onInstalled.addListener(async () => {
  await api.contextMenus.removeAll();
  api.contextMenus.create({ id: 'streamgrab', title: 'Download with StreamGrab', contexts: ['link', 'video', 'audio'] });
});
api.contextMenus.onClicked.addListener(async (info, tab) => {
  const source = info.mediaType ? info.srcUrl : info.linkUrl;
  const url = isWeb(source) ? source : info.frameUrl ?? info.pageUrl;
  let text = '✓';
  try {
    const request = await buildRequest(tab.id, { url, source: isWeb(source) ? 'src' : 'page', frameUrl: info.frameUrl });
    if (!info.mediaType) { request.kind = 'auto'; delete request.title; }
    await callApp('/api/downloads', { ...request, quality: 'best' });
  } catch (e) {
    text = '!';
    await api.action.setTitle({ tabId: tab.id, title: `StreamGrab: ${e.message}` });
  }
  await api.action.setBadgeText({ tabId: tab.id, text });
});

// ---- normal browser downloads ---------------------------------------------------
// Each download is paused, the user is asked, and the browser's own copy is only
// cancelled after the app has really started receiving the file.
const MIN_DOWNLOAD = 2 * 1024 * 1024; // smaller files stay with the browser
const dkey = (id) => `dl:${id}`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const resume = (id) => api.downloads.resume(id).catch(() => {});

async function appRunning() {
  const { token } = await api.storage.local.get('token');
  if (!token) return false;
  try { return (await fetch(`${APP}/api/ping`, { signal: AbortSignal.timeout(2000) })).ok; } catch { return false; }
}

async function onDownload(item) {
  const { captureDownloads } = await api.storage.local.get('captureDownloads');
  const url = item.finalUrl || item.url;
  if (captureDownloads === false || !isWeb(url) || item.incognito || item.byExtensionId
    || item.state !== 'in_progress') return;
  try { await api.downloads.pause(item.id); } catch { return; } // already finished
  let cur = item;
  for (let i = 0; i < 6; i++) { // the name and size arrive a moment after the start
    const [found] = await api.downloads.search({ id: item.id });
    if (!found || found.state === 'complete' || (found.state === 'interrupted' && !found.paused && !found.canResume)) return;
    cur = found;
    if (cur.filename && cur.totalBytes > 0) break;
    await sleep(250);
  }
  const size = cur.totalBytes > 0 ? cur.totalBytes : null;
  if ((size && size < MIN_DOWNLOAD) || !(await appRunning())) return resume(item.id);
  const name = (cur.filename || '').split(/[\\/]/).pop() || fileName(url);
  const rec = { id: item.id, url, name, size, referrer: item.referrer };
  const win = await api.windows.create({ url: api.runtime.getURL(`prompt.html?id=${item.id}`),
    type: 'popup', width: 460, height: 360 });
  rec.windowId = win.id;
  await api.storage.session.set({ [dkey(item.id)]: rec, [`win:${win.id}`]: item.id });
}
api.downloads?.onCreated.addListener((item) => { onDownload(item).catch(() => resume(item.id)); });

// Closing the prompt without choosing leaves the download to the browser.
api.windows.onRemoved.addListener(async (windowId) => {
  const id = (await api.storage.session.get(`win:${windowId}`))[`win:${windowId}`];
  if (id === undefined) return;
  await api.storage.session.remove([`win:${windowId}`, dkey(id)]);
  await resume(id);
});

async function handoff(rec, useCookies) {
  let jobId;
  try {
    const headers = { 'User-Agent': navigator.userAgent };
    if (isWeb(rec.referrer)) headers.Referer = rec.referrer;
    const request = { url: rec.url, kind: 'file', title: rec.name, headers, quality: 'best' };
    if (useCookies) request.cookies = await api.cookies.getAll({ url: rec.url });
    jobId = (await callApp('/api/downloads', request)).id;
    for (const end = Date.now() + 25000; ;) {
      const job = (await callApp('/api/downloads')).downloads.find((d) => d.id === jobId);
      if (!job) throw new Error('Removed in the app.');
      if (job.status === 'error') throw new Error(job.error);
      if (job.status === 'queued' || job.status === 'completed' || job.downloaded > 0) break;
      if (Date.now() > end) throw new Error('The app did not start the download.');
      await sleep(400);
    }
  } catch {
    // The app could not get the file (one-time link, login, app closed): the browser carries on.
    if (jobId) await callApp(`/api/downloads/${jobId}/remove`, {}).catch(() => {});
    return resume(rec.id);
  }
  await api.downloads.cancel(rec.id).catch(() => {});
  await api.downloads.erase({ id: rec.id }).catch(() => {});
}
