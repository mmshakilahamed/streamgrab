const api = globalThis.browser ?? globalThis.chrome;
const $ = (id) => document.getElementById(id);
const send = (message) => api.runtime.sendMessage(message);

(async () => {
  const style = new CSSStyleSheet();
  style.replaceSync(globalThis.StreamGrabPanelStyle);
  document.adoptedStyleSheets = [style];

  $('dashboard').onclick = async () => { await send({ type: 'openDashboard' }); window.close(); };
  const { showButton } = await api.storage.local.get('showButton');
  $('showButton').checked = showButton !== false;
  $('showButton').onchange = (e) => api.storage.local.set({ showButton: e.target.checked });

  const { captureDownloads } = await api.storage.local.get('captureDownloads');
  $('capture').checked = captureDownloads !== false;
  $('capture').onchange = (e) => api.storage.local.set({ captureDownloads: e.target.checked });

  // Firefox lets users withhold site access.
  const everywhere = { origins: ['<all_urls>'] };
  $('permission').hidden = await api.permissions.contains(everywhere);
  $('grant').onclick = () => api.permissions.request(everywhere).then(() => window.close());

  send({ type: 'status' }).then((r) => {
    $('status').className = r.ok ? 'sg-ok' : 'sg-error';
    $('status').textContent = r.ok ? '● App connected' : r.error;
  });

  const [tab] = await api.tabs.query({ active: true, currentWindow: true });
  globalThis.StreamGrabPanel($('panel'), { send, tabId: tab.id, context: () => ({}) }).open();
})();
