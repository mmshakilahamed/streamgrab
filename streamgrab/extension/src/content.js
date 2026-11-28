// Shows a "Download this video" button on the video that is playing.
(() => {
  const api = globalThis.browser ?? globalThis.chrome;
  const send = (message) => api.runtime.sendMessage(message);

  // On the app's own dashboard, pick up the pairing key and do nothing else.
  if (location.origin === 'http://127.0.0.1:9614') {
    const token = document.querySelector('meta[name="streamgrab-token"]')?.content;
    if (token && window === window.top) {
      send({ type: 'pair', token }).then((r) => {
        const note = document.getElementById('paired');
        if (r?.ok && note) note.textContent = '✓ Extension connected.';
      });
    }
    return;
  }

  let enabled = true;
  let videos = [];
  let current = null;
  let widget = null;
  let ticks = 0;
  const dismissed = new WeakMap(); // video -> source that was dismissed

  // Videos, including those inside open shadow roots (used by several players).
  function findVideos(root, out = []) {
    for (const node of root.querySelectorAll('*')) {
      if (node.tagName === 'VIDEO') out.push(node);
      if (node.shadowRoot) findVideos(node.shadowRoot, out);
    }
    return out;
  }

  function area(video) {
    const r = video.getBoundingClientRect();
    if (r.width < 220 || r.height < 120) return 0;
    const w = Math.min(r.right, innerWidth) - Math.max(r.left, 0);
    const h = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
    if (w < 120 || h < 80) return 0;
    const style = getComputedStyle(video);
    return style.visibility === 'hidden' || style.opacity === '0' ? 0 : w * h;
  }

  function choose() {
    const usable = videos.filter((v) => v.isConnected && area(v) && dismissed.get(v) !== v.currentSrc);
    const playing = usable.filter((v) => !v.paused && !v.ended);
    if (playing.length) {
      // Prefer videos with sound over silent background loops, then the biggest.
      return playing.sort((a, b) => (a.muted - b.muted) || (area(b) - area(a)))[0];
    }
    if (usable.includes(current)) return current;
    return usable.filter((v) => v.currentTime > 0).sort((a, b) => area(b) - area(a))[0] ?? null;
  }

  // On feed pages, find the address of the post that contains the video.
  function postLink(video) {
    const rules = [
      [/(^|\.)(x|twitter)\.com$/, 'article', 'a[href*="/status/"] time', (n) => n.closest('a')],
      [/(^|\.)reddit\.com$/, 'shreddit-post', null, (n) => n.getAttribute('permalink')],
      [/(^|\.)instagram\.com$/, 'article', 'a[href*="/p/"], a[href*="/reel/"]', (n) => n],
    ];
    const rule = rules.find(([host]) => host.test(location.hostname));
    if (!rule) return null;
    let node = video;
    while (node && !node.matches?.(rule[1])) node = node.parentElement ?? node.getRootNode().host;
    if (!node) return null;
    const target = rule[2] ? node.querySelector(rule[2]) : node;
    const found = target && rule[3](target);
    const href = typeof found === 'string' ? found : found?.getAttribute('href');
    return href ? new URL(href, location.href).href : null;
  }

  function context() {
    const video = current;
    const src = video?.currentSrc || '';
    return {
      videoSrc: /^https?:/.test(src) ? src : null,
      frameUrl: location.href,
      linkUrl: video ? postLink(video) : null,
    };
  }

  function createWidget() {
    const host = document.createElement('streamgrab-button');
    host.style.cssText = 'all:initial;position:fixed;z-index:2147483647;display:none;';
    const shadow = host.attachShadow({ mode: 'closed' });
    const style = document.createElement('style');
    style.textContent = `${globalThis.StreamGrabPanelStyle}
      .bar { display:flex; justify-content:flex-end; gap:2px; }
      .main, .close { font:600 13px system-ui,sans-serif; cursor:pointer; border:0; color:#fff; background:#1f6feb; padding:8px 12px; box-shadow:0 2px 10px #0007; }
      .main { border-radius:8px 0 0 8px; } .close { border-radius:0 8px 8px 0; background:#17191ccc; padding:8px 10px; }
      .panel { margin-top:6px; width:270px; max-height:min(360px,70vh); overflow:auto; background:#1b1e23; color:#eef0f3; border:1px solid #3a404a; border-radius:10px; padding:10px; box-shadow:0 8px 30px #0009; font:13px system-ui,sans-serif; box-sizing:border-box; }
      .panel[hidden] { display:none; }`;
    const bar = document.createElement('div');
    bar.className = 'bar';
    const main = document.createElement('button');
    main.className = 'main';
    const close = document.createElement('button');
    close.className = 'close';
    close.textContent = '✕';
    close.title = 'Hide for this video';
    const panel = document.createElement('div');
    panel.className = 'panel';
    panel.hidden = true;
    bar.append(main, close);
    shadow.append(style, bar, panel);
    const chooser = globalThis.StreamGrabPanel(panel, { send, context });
    // Keep clicks away from the page's player controls.
    for (const type of ['click', 'dblclick', 'mousedown', 'mouseup', 'pointerdown', 'pointerup', 'keydown']) {
      host.addEventListener(type, (e) => e.stopPropagation());
    }
    main.addEventListener('click', (e) => {
      if (!e.isTrusted || current?.mediaKeys) return;
      panel.hidden = !panel.hidden;
      if (!panel.hidden) chooser.open();
      place();
    });
    close.addEventListener('click', (e) => {
      if (!e.isTrusted) return;
      if (current) dismissed.set(current, current.currentSrc);
      panel.hidden = true;
      current = null;
      refresh();
    });
    return { host, main, panel };
  }

  function place() {
    if (!widget || !current) return;
    const r = current.getBoundingClientRect();
    const { offsetWidth: w, offsetHeight: h } = widget.host;
    const left = Math.max(4, Math.min(r.right - w - 10, innerWidth - w - 4));
    const top = Math.max(4, Math.min(r.top + 10, innerHeight - h - 4));
    widget.host.style.left = `${left}px`;
    widget.host.style.top = `${top}px`;
  }

  function refresh() {
    // While the menu is open it stays attached to its video.
    const open = widget && !widget.panel.hidden && current?.isConnected;
    const next = open ? current : enabled ? choose() : null;
    if (next !== current && widget) widget.panel.hidden = true;
    current = next;
    if (!current || !enabled || document.fullscreenElement) {
      if (widget) widget.host.style.display = 'none';
      return;
    }
    widget ??= createWidget();
    if (!widget.host.isConnected) document.documentElement.append(widget.host);
    const protectedVideo = Boolean(current.mediaKeys);
    widget.main.textContent = protectedVideo ? 'Protected video (DRM): can’t download' : '⬇ Download this video';
    if (protectedVideo) widget.panel.hidden = true;
    widget.host.style.display = 'block';
    place();
  }

  function tick() {
    // A full scan is the costly part, so do it less often than repositioning.
    if (ticks++ % 5 === 0) videos = findVideos(document);
    refresh();
  }

  api.storage.local.get('showButton').then(({ showButton }) => { enabled = showButton !== false; });
  api.storage.onChanged.addListener((changes) => {
    if (changes.showButton) { enabled = changes.showButton.newValue !== false; refresh(); }
  });
  document.addEventListener('playing', (e) => {
    if (e.target?.tagName === 'VIDEO' && !videos.includes(e.target)) videos.push(e.target);
    refresh();
  }, true);
  addEventListener('scroll', place, { capture: true, passive: true });
  addEventListener('resize', place, { passive: true });
  document.addEventListener('fullscreenchange', refresh);
  const timer = setInterval(() => {
    if (!api.runtime?.id) { clearInterval(timer); widget?.host.remove(); return; } // extension reloaded
    if (!document.hidden) tick();
  }, 700);
  tick();
})();
