const api = globalThis.browser ?? globalThis.chrome;
const $ = (id) => document.getElementById(id);
const id = Number(new URLSearchParams(location.search).get('id'));
const send = (m) => api.runtime.sendMessage(m);

function size(n) {
  if (!n) return 'Size unknown';
  return n >= 2 ** 30 ? `${(n / 2 ** 30).toFixed(2)} GB` : `${(n / 2 ** 20).toFixed(n >= 100 * 2 ** 20 ? 0 : 1)} MB`;
}
function decide(choice) {
  document.querySelectorAll('button').forEach((b) => { b.disabled = true; });
  send({ type: 'dlDecision', id, choice, cookies: $('login').checked }).finally(() => window.close());
}
send({ type: 'dlInfo', id }).then((r) => {
  if (!r?.ok) throw new Error(r?.error);
  $('name').textContent = r.info.name;
  $('meta').textContent = `${size(r.info.size)} · from ${r.info.host}`;
  $('login').checked = r.info.sendCookies;
}).catch((e) => {
  $('error').hidden = false;
  $('error').textContent = e.message || 'This download was already handled.';
  document.querySelectorAll('button').forEach((b) => { b.disabled = true; });
  setTimeout(() => window.close(), 2500);
});
$('app').onclick = () => decide('app');
$('browser').onclick = () => decide('browser');
