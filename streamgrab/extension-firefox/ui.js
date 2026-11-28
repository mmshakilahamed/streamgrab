// The download chooser, shared by the on-video button and the toolbar popup.
globalThis.StreamGrabPanel = (root, { send, tabId, context }) => {
  const api = globalThis.browser ?? globalThis.chrome;
  let view = 0; // ignores answers that arrive after the user moved on

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  };
  // Pages must not be able to trigger downloads with synthetic clicks.
  const button = (className, text, onClick) => {
    const b = el('button', className, text);
    b.type = 'button';
    b.addEventListener('click', (e) => { if (e.isTrusted) onClick(); });
    return b;
  };
  async function ask(message) {
    try {
      const reply = await send({ ...message, tabId });
      return reply ?? { ok: false, error: 'No answer from the extension.' };
    } catch {
      return { ok: false, error: 'The extension was updated. Reload this page.' };
    }
  }

  async function list() {
    const mine = ++view;
    const reply = await ask({ type: 'list', context: context() });
    if (mine !== view) return;
    if (!reply.ok) return root.replaceChildren(el('p', 'sg-error', reply.error));
    if (!reply.choices.length) {
      return root.replaceChildren(el('p', 'sg-note', 'Nothing detected yet. Press play on the video, then try again.'),
        button('sg-link', 'Refresh', list));
    }
    root.replaceChildren(...reply.choices.map((choice) => {
      const b = button('sg-choice', '', () => details(choice));
      b.append(el('strong', '', choice.label), el('span', '', choice.detail));
      b.title = choice.url;
      return b;
    }), button('sg-link', 'Refresh list', list));
  }

  async function details(choice) {
    const mine = ++view;
    const back = button('sg-link', '← Other options', list);
    if (choice.drm) {
      return root.replaceChildren(back, el('p', 'sg-error',
        'This stream is protected with DRM, so it cannot be downloaded.'));
    }
    const status = el('p', 'sg-note', 'Checking available qualities…');
    const grid = el('div', 'sg-grid');
    const start = async (quality) => {
      grid.querySelectorAll('button').forEach((b) => { b.disabled = true; });
      const reply = await ask({ type: 'download', choice, quality });
      if (mine !== view) return;
      if (!reply.ok) {
        status.className = 'sg-error';
        status.textContent = reply.error;
        grid.querySelectorAll('button').forEach((b) => { b.disabled = false; });
        return;
      }
      view++;
      root.replaceChildren(el('p', 'sg-ok', '✓ Added to StreamGrab'),
        button('sg-primary', 'View progress', () => ask({ type: 'openDashboard' })),
        button('sg-link', 'Download something else', list));
    };
    const best = button('sg-primary', 'Best quality', () => start('best'));
    const audio = button('sg-quality', 'Audio only (MP3)', () => start('audio'));
    grid.append(best, audio);

    const login = el('label', 'sg-check');
    const box = el('input');
    box.type = 'checkbox';
    box.checked = Boolean((await api.storage.local.get('sendCookies')).sendCookies);
    box.addEventListener('change', async (e) => {
      if (!e.isTrusted) return;
      await api.storage.local.set({ sendCookies: box.checked });
      details(choice);
    });
    login.append(box, ' Use my site login (sends this site’s cookies to the app)');
    if (mine !== view) return;
    root.replaceChildren(back, el('strong', 'sg-heading', choice.label), grid, status, login);

    const reply = await ask({ type: 'probe', choice });
    if (mine !== view) return;
    if (!reply.ok) {
      status.className = 'sg-error';
      status.textContent = reply.error;
      return;
    }
    const { info } = reply;
    if (info.is_live) {
      grid.remove();
      status.textContent = 'This is a live broadcast. Download it after it has ended.';
      return;
    }
    for (const q of info.qualities) {
      const size = q.size ? ` · ~${(q.size / 2 ** 20).toFixed(0)} MB` : '';
      grid.insertBefore(button('sg-quality', `${q.height}p${size}`, () => start(String(q.height))), audio);
    }
    status.textContent = [choice.source === 'page' && info.title, // stream names are meaningless
      info.videos_on_page > 1 && `${info.videos_on_page} videos found; this picks the first.`]
      .filter(Boolean).join(' — ');
  }

  return { open: list };
};

globalThis.StreamGrabPanelStyle = `
.sg-choice, .sg-quality, .sg-primary, .sg-link { font: 13px/1.35 system-ui, sans-serif; cursor: pointer;
  border: 1px solid #3a404a; border-radius: 7px; background: #262a31; color: #eef0f3; padding: 7px 10px; }
.sg-choice { display: block; width: 100%; text-align: left; margin: 0 0 6px; }
.sg-choice strong { display: block; }
.sg-choice span { display: block; color: #a8b0bb; font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sg-choice:hover, .sg-quality:hover { border-color: #4c8dff; }
.sg-primary { background: #1f6feb; border-color: #1f6feb; color: #fff; font-weight: 600; }
.sg-link { background: none; border: 0; color: #82b1ff; padding: 4px 0; }
.sg-grid { display: grid; gap: 6px; margin: 8px 0; }
.sg-heading { display: block; margin-top: 4px; }
.sg-note, .sg-error, .sg-ok { margin: 6px 0; font-size: 12px; overflow-wrap: anywhere; }
.sg-note { color: #a8b0bb; } .sg-error { color: #ff8585; } .sg-ok { color: #5fd39a; font-size: 14px; }
.sg-check { display: flex; gap: 6px; align-items: flex-start; font-size: 11px; color: #a8b0bb; cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
`;
