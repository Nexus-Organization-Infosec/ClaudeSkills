/* Deck engine: stage, effects, 3D, transitions, presenter view. Generic: content lives in slides.html, scenes.js and deck.json. */
(function () {
  const ASSETS = window.ASSETS || {};
  const DECK = window.DECK || {};
  const params = new URLSearchParams(location.search);
  const isPresenter = params.get('view') === 'presenter';
  const still = params.has('still');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  /* ---------- Theme, language, timing: all from deck.json ---------- */
  const TH = Object.assign({ bg: '#101418', bg3: '#1B2228', line: '#2A333B', line2: '#3C4852', text: '#EEF2F5', muted: '#A7B3BD', accentD: '#1E6F8F', accent: '#3FA7CF', accentL: '#86CDE8' }, DECK.theme);
  const BG = TH.bg;
  const rgb = hex => { const v = parseInt(hex.slice(1), 16); return [v >> 16 & 255, v >> 8 & 255, v & 255]; };
  const int = hex => parseInt(hex.slice(1), 16);
  const glv = (hex, k) => 'vec3(' + rgb(hex).map(v => Math.min(1, v / 255 * (k || 1)).toFixed(4)).join(', ') + ')';   /* colour as GLSL constant */
  const BGB = rgb(BG);
  const SHADE = BGB[0] + BGB[1] + BGB[2] > 380 ? 0.2 : 0.45;   /* ground shadow: lighter on light slides */
  const GOAL_SECONDS = (DECK.goalMinutes || 7) * 60, TOTAL_SECONDS = (DECK.maxMinutes || 10) * 60;
  const clock = s => Math.floor(s / 60) + ':' + String(Math.round(s % 60)).padStart(2, '0');
  const STR = Object.assign({}, (window.DECK_STRINGS || {}).en, (window.DECK_STRINGS || {})[DECK.lang || 'en'], DECK.strings);
  const say = (key, v) => String(STR[key] || key).replace(/\{(\w+)\}/g, (m, k) => (v && k in v ? v[k] : m));

  const viewport = document.getElementById('viewport');
  const stage = document.getElementById('stage');
  const slides = Array.from(stage.querySelectorAll('.slide'));
  const N = slides.length;
  const notesPanel = document.getElementById('notesPanel');
  const help = document.getElementById('help');
  const blackout = document.getElementById('blackout');
  const toastEl = document.getElementById('toast');
  const progressBar = document.getElementById('progressBar');
  let index = -1;
  let scale = 1;

  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  /* ---------- Preparation: images, config texts, slide numbers ---------- */
  /* fallback pictures for print, presenter view and machines without WebGL */
  slides.forEach((s, i) => {
    s.querySelectorAll('.three[data-scene]').forEach(el => {
      if (el.querySelector('.three-snap')) return;
      const im = new Image(); im.className = 'three-snap'; im.alt = el.dataset.alt || ''; im.dataset.src = 'still' + (i + 1); el.prepend(im);
    });
    s.querySelectorAll('.relief[data-relief]').forEach(el => {
      if (el.querySelector('.relief-photo')) return;
      const im = new Image(); im.className = 'relief-photo'; im.alt = el.dataset.alt || ''; im.dataset.src = 'photo_' + el.dataset.relief; el.prepend(im);
    });
  });
  document.querySelectorAll('img[data-src], image[data-src]').forEach(img => {
    const src = ASSETS[img.dataset.src];
    if (!src) { img.style.visibility = 'hidden'; return; }
    if (img.tagName.toLowerCase() === 'image') img.setAttribute('href', src); else img.src = src;
  });
  document.querySelectorAll('[data-config]').forEach(el => {
    const v = String(DECK[el.dataset.config] || '').trim();
    if (v) el.textContent = v; else el.hidden = true;
  });
  slides.forEach((s, i) => {
    s.setAttribute('role', 'group');
    s.setAttribute('aria-roledescription', say('slide'));
    s.setAttribute('aria-label', `${say('slideOf', { n: i + 1, all: N })}: ${s.dataset.label}`);
    s.setAttribute('aria-hidden', 'true');
    const f = document.createElement('div');
    f.className = 'folio';
    f.textContent = `${i + 1} / ${N}`;
    s.appendChild(f);
  });
  /* Pixel icons from 12 x 12 grids (g = accent, w = light, d = dark accent). Add your own in scenes.js via window.ICONS. */
  (function pixelIcons() {
    const ICONS = Object.assign({
      laptop: ['............', '.gggggggggg.', '.gddddddddg.', '.gdwwwwdddg.', '.gddddddddg.', '.gdwwwwwwdg.',
        '.gddddddddg.', '.gggggggggg.', '............', 'gggggggggggg', '.gggggggggg.', '............'],
      headset: ['...gggggg...', '..gg....gg..', '.gg......gg.', '.g........g.', '.g........g.', 'ww........ww',
        'ww........ww', 'ww........ww', 'ww.......gww', '.........g..', '......ggg...', '............'],
      server: ['.gggggggggg.', '.gddddddwdg.', '.gggggggggg.', '............', '.gggggggggg.', '.gddddddwdg.',
        '.gggggggggg.', '............', '.gggggggggg.', '.gddddddwdg.', '.gggggggggg.', '............'],
      pin: ['....gggg....', '...gggggg...', '..gggwwggg..', '..ggwwwwgg..', '..ggwwwwgg..', '..gggwwggg..',
        '...gggggg...', '...gggggg...', '....gggg....', '.....gg.....', '............', '..dddddddd..'],
      doc: ['...wwwwww...', '.wwwwwwwwww.', '.w........w.', '.w.g.dddd.w.', '.w........w.', '.w.g.dddd.w.',
        '.w........w.', '.w.g.dddd.w.', '.w........w.', '.w.g.dddd.w.', '.w........w.', '.wwwwwwwwww.'],
    }, window.ICONS || {});
    const cls = { g: 'pg', w: 'pw', d: 'pd' };
    stage.querySelectorAll('svg.pixel-icon[data-icon]').forEach((svg, n) => {
      const rows = ICONS[svg.dataset.icon];
      if (!rows) return;
      svg.setAttribute('viewBox', '0 0 192 192');
      let out = '';
      rows.forEach((row, y) => Array.from(row).forEach((ch, x) => {
        if (!cls[ch]) return;
        const delay = Math.round(350 + n * 160 + Math.hypot(x - 5.5, y - 5.5) * 30 + Math.random() * 90);
        out += `<rect class="${cls[ch]}" x="${x * 16 + 1}" y="${y * 16 + 1}" width="14" height="14" style="--pd:${delay}ms"/>`;
      }));
      svg.innerHTML = out;
    });
  })();
  document.querySelectorAll('[data-str]').forEach(el => { const t = say(el.dataset.str); el.setAttribute('aria-label', t); el.title = t; });
  help.setAttribute('aria-label', say('shortcuts'));
  help.firstElementChild.innerHTML = `<h4>${say('shortcuts')}</h4><dl>${(STR.help || []).map(([k, t]) => `<dt>${k}</dt><dd>${t}</dd>`).join('')}</dl><p>${say('presenterHint')}</p>`;
  if (isPresenter) { setupPresenter(); return; }

  /* ---------- Scaling ---------- */
  function fit() {
    const notesH = document.body.classList.contains('notes-open') ? notesPanel.offsetHeight : 0;
    const vw = innerWidth, vh = Math.max(120, innerHeight - notesH);
    scale = Math.min(vw / 1920, vh / 1080);
    const x = (vw - 1920 * scale) / 2, y = (vh - 1080 * scale) / 2;
    stage.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
  }
  addEventListener('resize', fit);
  fit();

  /* ---------- Pixel relief: only on the active slide ---------- */
  const reliefs = new Map();
  const pixelRatio = () => Math.max(0.75, Math.min(2.5, scale * (devicePixelRatio || 1)));
  const reliefPool = new Map();
  const buildReliefs = i => Array.from(slides[i].querySelectorAll('.relief')).map(el => {
    el.classList.remove('pixel-relief-fallback', 'sharp');
    return PixelRelief.mount(el, {
      source: ASSETS['relief_' + el.dataset.relief], background: BG, hold: true,
      fit: el.dataset.fit || 'cover', portraitZoom: 1.03, minCellPx: +el.dataset.cell || 3.6, brightness: +el.dataset.bright || 1.12,
      sharp: el.dataset.sharp !== undefined, spark: el.dataset.spark || TH.accentL, instant: still || reduced,   /* data-sharp: the pixels turn into the real picture */
      onSharp: on => el.classList.toggle('sharp', on),
      size: +el.dataset.size || 0.86, depth: +el.dataset.depth || 0.045,
      tiltX: 0.3, tiltY: 0.18, drift: 0.035, liftRadius: 0.2,
      origin: (el.dataset.origin || '0.5,0.5').split(',').map(Number),
      intro: still ? 0 : (+el.dataset.intro || 2200),
      pixelRatio: pixelRatio(),
    });
  });
  function mountReliefs(i, how) {
    if (typeof PixelRelief === 'undefined') return;
    const old = reliefs.get(i);
    if (old) { clearTimeout(old.timer); old.list.forEach(h => h.destroy()); reliefs.delete(i); }
    const list = reliefPool.get(i) || buildReliefs(i);
    reliefPool.delete(i);
    list.forEach(h => h.begin(how && how.built ? 0 : undefined, pixelRatio()));
    reliefs.set(i, { list, timer: null });
  }
  /* prepare the reliefs of the neighbouring slides */
  function nextRelief() {
    if (typeof PixelRelief === 'undefined') return false;
    reliefPool.forEach((list, k) => { if (Math.abs(k - index) > 1) { list.forEach(h => h.destroy()); reliefPool.delete(k); } });
    const n = [index + 1, index - 1].find(k => slides[k] && !reliefPool.has(k) && !reliefs.has(k) && slides[k].querySelector('.relief'));
    if (n === undefined) return false;
    reliefPool.set(n, buildReliefs(n));
    return true;
  }
  function unmountReliefs(i) {
    const r = reliefs.get(i);
    if (!r) return;
    r.list.forEach(h => h.pause());
    r.timer = setTimeout(() => { r.list.forEach(h => h.destroy()); reliefs.delete(i); }, 2200);
  }

  /* ---------- Effects: run on entering a slide; the DOM always holds the final state ---------- */
  const GLYPHS = '01';   /* text resolves out of binary digits */
  const fxState = new Map();

  /* text decodes character by character (data-fx="decode") */
  function decode(el, st) {
    const final = el.dataset.final || (el.dataset.final = el.textContent);
    const delay = +el.dataset.delay || 0, dur = +el.dataset.dur || 900;
    el.textContent = '';
    const chars = [];
    final.split(/(\s+)/).forEach(part => {
      if (!part) return;
      if (/^\s+$/.test(part)) { el.appendChild(document.createTextNode(part)); return; }
      const word = document.createElement('span');
      word.className = 'dw';
      for (const ch of part) {
        const c = document.createElement('span');
        c.className = 'dc';
        c.textContent = ch;
        word.appendChild(c);
        chars.push(c);
      }
      el.appendChild(word);
    });
    chars.forEach(c => { c.style.width = (c.getBoundingClientRect().width / scale) + 'px'; });
    const finals = chars.map(c => c.textContent);
    const t0 = performance.now() + delay;
    const reveal = chars.map((c, k) => t0 + (k / chars.length) * dur * 0.75 + Math.random() * dur * 0.25);
    const done = () => { el.textContent = final; };
    st.cleanups.push(done);
    let last = 0;
    const step = now => {
      if (!st.alive) return;
      const swap = now - last > 55;
      if (swap) last = now;
      let pending = 0;
      chars.forEach((c, k) => {
        if (now >= reveal[k]) {
          if (c.classList.contains('scr')) { c.textContent = finals[k]; c.classList.remove('scr'); }
        } else {
          pending++;
          if (swap || !c.classList.contains('scr')) { c.textContent = GLYPHS[Math.random() * GLYPHS.length | 0]; c.classList.add('scr'); }
        }
      });
      if (pending) requestAnimationFrame(step); else done();
    };
    requestAnimationFrame(step);
  }

  /* number counts up (data-count) */
  function countUp(el, st) {
    const to = +el.dataset.count, from = +(el.dataset.from || 0);
    const delay = +el.dataset.delay || 0, dur = +el.dataset.dur || 1200;
    const fmt = v => String(v).padStart(+el.dataset.pad || 0, '0');
    const t0 = performance.now() + delay;
    el.textContent = fmt(from);
    st.cleanups.push(() => { el.textContent = fmt(to); });
    const step = now => {
      if (!st.alive) return;
      const x = Math.min(1, Math.max(0, (now - t0) / dur));
      el.textContent = fmt(Math.round(from + (to - from) * (1 - Math.pow(1 - x, 3))));
      if (x < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  /* text builds up as a pixel relief, then turns sharp (data-fx="pixeltext") */
  function pixelText(el, st) {
    if (typeof PixelRelief === 'undefined') return;
    const pad = 30, cell = 4;
    const w = el.offsetWidth, h = el.offsetHeight;
    if (!w || !h) return;
    const cs = getComputedStyle(el);
    const full = document.createElement('canvas');
    full.width = w + 2 * pad;
    full.height = h + 2 * pad;
    const ctx = full.getContext('2d');
    ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
    ctx.fillStyle = cs.color;
    ctx.textBaseline = 'alphabetic';
    const asc = ctx.measureText('Hg').fontBoundingBoxAscent || parseFloat(cs.fontSize) * 0.92;
    const box = el.getBoundingClientRect();
    const k = w / box.width;
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const txt = node.textContent;
      if (!txt.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const rc = range.getClientRects()[0];
      if (!rc) continue;
      ctx.fillText(txt.replace(/^\s+/, ''), pad + (rc.left - box.left) * k, pad + (rc.top - box.top) * k + asc);
    }
    const small = document.createElement('canvas');
    small.width = Math.round(full.width / cell);
    small.height = Math.round(full.height / cell);
    const sctx = small.getContext('2d');
    sctx.imageSmoothingQuality = 'high';
    sctx.drawImage(full, 0, 0, small.width, small.height);
    const layer = document.createElement('div');
    layer.className = 'pxt-layer';
    layer.style.inset = `-${pad}px`;
    el.appendChild(layer);
    el.style.transition = 'none';
    el.classList.add('pxt-run');
    void el.offsetWidth;
    el.style.transition = '';
    let handle = null;
    const finish = () => {
      if (!layer.isConnected) return;
      el.classList.remove('pxt-run');                 /* the sharp text fades in through .pxtext */
      if (handle && handle.dissolve) handle.dissolve(600);
      st.timers.push(setTimeout(() => { if (handle) handle.destroy(); layer.remove(); }, 1100));
    };
    handle = PixelRelief.mount(layer, {
      source: small.toDataURL('image/png'), transparent: true, fit: 'contain', background: BG,
      origin: (el.dataset.origin || '0,0.5').split(',').map(Number),
      intro: +el.dataset.intro || 1500, size: 0.92, depth: 0.03, tiltX: 0.12, tiltY: 0.08,
      lift: 1.2, liftRadius: 0.35, drift: 0, minCellPx: 0, minLuminance: 0, brightness: 1, click: false,
      pixelRatio: pixelRatio(),
      onBuilt: () => st.timers.push(setTimeout(finish, 250)),
    });
    if (!layer.querySelector('canvas')) finish();
    st.cleanups.push(() => { el.classList.remove('pxt-run'); if (handle) handle.destroy(); layer.remove(); });
  }

  /* dots travel through diagrams (animateMotion with data-begin in ms) */
  function runMotion(slide, st) {
    slide.querySelectorAll('animateMotion[data-begin]').forEach(m => {
      const el = m.parentElement;
      el.setAttribute('opacity', '0');
      if (reduced || typeof m.beginElement !== 'function') return;
      const begin = +m.dataset.begin || 0;
      st.timers.push(setTimeout(() => {
        try { m.beginElement(); el.setAttribute('opacity', '1'); } catch (e) {}
      }, begin));
      if (m.dataset.hide) st.timers.push(setTimeout(() => el.setAttribute('opacity', '0'), begin + +m.dataset.hide));
    });
  }

  /* elements with data-at appear at that time (ms after entering the slide) */
  function runSequence(slide, st) {
    slide.querySelectorAll('[data-at]').forEach(el => {
      el.classList.remove('on');
      if (reduced) { el.classList.add('on'); return; }
      st.timers.push(setTimeout(() => el.classList.add('on'), +el.dataset.at || 0));
    });
  }

  /* text steps through the values in data-seq at the times in data-seq-at */
  function runSeq(el, st) {
    const vals = el.dataset.seq.split('|');
    const at = (el.dataset.seqAt || '').split('|').map(Number);
    el.textContent = vals[0];
    vals.forEach((v, k) => {
      if (!k) return;
      st.timers.push(setTimeout(() => {
        el.textContent = v;
        el.classList.remove('flash');
        void el.offsetWidth;
        el.classList.add('flash');
      }, at[k] || 0));
    });
    st.cleanups.push(() => { el.textContent = vals[vals.length - 1]; el.classList.remove('flash'); });
  }

  /* text types itself (data-fx="type") */
  function typeText(el, st) {
    const final = el.dataset.final || (el.dataset.final = el.textContent);
    const delay = +el.dataset.delay || 0, speed = +el.dataset.speed || 30;
    el.textContent = '';
    const t0 = performance.now() + delay;
    st.cleanups.push(() => { el.textContent = final; });
    const step = now => {
      if (!st.alive) return;
      const n = Math.max(0, Math.floor((now - t0) / speed));
      el.textContent = final.slice(0, n);
      if (n < final.length) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  function fxEnter(i) {
    const slide = slides[i];
    const st = { alive: true, timers: [], cleanups: [] };
    fxState.set(i, st);
    if (still) { document.body.classList.add('static'); slide.querySelectorAll('[data-at]').forEach(el => el.classList.add('on')); return; }   /* still mode: everything in its final state */
    runMotion(slide, st);
    runSequence(slide, st);
    runChecks(slide, st);
    if (reduced) return;
    slide.querySelectorAll('[data-fx~="decode"]').forEach(el => decode(el, st));
    slide.querySelectorAll('[data-fx~="type"]').forEach(el => typeText(el, st));
    slide.querySelectorAll('[data-seq]').forEach(el => runSeq(el, st));
    slide.querySelectorAll('[data-count]').forEach(el => countUp(el, st));
    slide.querySelectorAll('[data-fx~="pixeltext"]').forEach(el => pixelText(el, st));
  }
  function fxLeave(i) {
    const st = fxState.get(i);
    if (!st) return;
    st.alive = false;
    st.timers.forEach(clearTimeout);
    st.cleanups.forEach(f => f());
    fxState.delete(i);
    slides[i].querySelectorAll('animateMotion[data-begin]').forEach(m => m.parentElement.setAttribute('opacity', '0'));
  }

  /* ============================================================
     3D models (three.js r149, MIT). Run only on the active slide.
     Print, presenter view and machines without WebGL show a still (.three-snap) instead.
     ============================================================ */
  const C3 = { bg: int(TH.bg), bg3: int(TH.bg3), line: int(TH.line), line2: int(TH.line2), text: int(TH.text), muted: int(TH.muted), accentD: int(TH.accentD), accent: int(TH.accent), accentL: int(TH.accentL) };

  /* embedded models: unpack once, then serve from memory */
  const glbCache = new Map();
  const parseGlb = key => {
    if (!glbCache.has(key)) glbCache.set(key, new Promise(resolve => {
      const src = ASSETS[key];
      if (!src || typeof THREE === 'undefined' || !THREE.GLTFLoader) { resolve(null); return; }
      if (THREE.ColorManagement) THREE.ColorManagement.legacyMode = false;
      const bin = atob(src.slice(src.indexOf(',') + 1)), buf = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
      new THREE.GLTFLoader().parse(buf.buffer, '', gltf => {
        gltf.scene.traverse(o => {   /* some models ship without normals and would look faceted: shade them softly, keep real edges */
          if (!o.isMesh || o.geometry.attributes.normal) return;
          o.geometry = smoothEdges(THREE, o.geometry, 35);
          [].concat(o.material).forEach(m => { m.flatShading = false; });
        });
        resolve(gltf);
      }, () => resolve(null));
    }));
    return glbCache.get(key);
  };

  /* One graphics engine for all 3D slides: one WebGL context, shaders and textures stay loaded.
     The canvas moves to whichever scene is running. quality drops by itself if the machine cannot keep up. */
  let shared3D = null;
  function engine3D() {
    if (shared3D !== null) return shared3D || null;
    const T = THREE;
    if (T.ColorManagement) T.ColorManagement.legacyMode = false;   /* read colours as sRGB, like in the GLB files */
    let renderer;
    try { renderer = new T.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' }); } catch (e) { shared3D = false; return null; }
    renderer.outputEncoding = T.sRGBEncoding;
    renderer.toneMapping = T.ACESFilmicToneMapping;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = T.PCFSoftShadowMap;
    const pmrem = new T.PMREMGenerator(renderer);
    const env = T.RoomEnvironment ? pmrem.fromScene(new T.RoomEnvironment(), 0.04).texture : null;
    pmrem.dispose();
    renderer.domElement.addEventListener('webglcontextlost', () => {
      if (!shared3D || shared3D.renderer !== renderer) return;
      shared3D = null;
      renderer.domElement.remove();
      pool3D.forEach(list => list.forEach(h => h.pause())); pool3D.clear(); trash.length = 0;
      setTimeout(() => { if (scenesOf(index).length) mount3D(index, null); }, 300);
    });
    return (shared3D = { renderer, env, owner: null, quality: 1, ratio: 0, drops: 0 });
  }

  const Scene3D = {
    ok: typeof THREE !== 'undefined',
    /* builds the complete scene; its clock only starts with start() */
    mount(container, def) {
      const none = { ready: Promise.resolve(), start() {}, pause() {}, stamp() {}, warm() {}, portrait() { return null; }, destroy() {} };
      const R = this.ok && def ? engine3D() : null;
      if (!R) return none;
      const T = THREE;
      const renderer = R.renderer;
      const W = container.clientWidth, H = container.clientHeight;
      /* The canvas is always as large as the whole slide: flying pixels are never clipped, and a slide change
         never makes the graphics card allocate anything (resizing a canvas cost up to 650 ms on integrated GPUs) */
      const X0 = container.offsetLeft, Y0 = container.offsetTop, V = { l: X0, t: Y0, r: 1920 - X0 - W, b: 1080 - Y0 - H };
      V.w = W + V.l + V.r; V.h = H + V.t + V.b;
      const ratio = () => pixelRatio();

      const scene = new T.Scene();
      const camera = new T.PerspectiveCamera(def.fov || 30, W / H, 0.1, 200);
      camera.setViewOffset(W, H, -V.l, -V.t, V.w, V.h);
      const toBox = p => ({ x: (p.x + 1) / 2 * V.w - V.l, y: (1 - p.y) / 2 * V.h - V.t });   /* camera coordinates to frame pixels */
      const root = new T.Group();
      scene.add(root);
      /* studio light: room environment for reflections, key light with soft shadow, rim light in the accent colour */
      const envTex = R.env;
      scene.environment = envTex;
      scene.add(new T.HemisphereLight(C3.text, C3.bg, envTex ? 0.25 : 0.85));
      const key = new T.DirectionalLight(0xFFFFFF, envTex ? 1.6 : 1.0);
      key.position.set(4, 8, 5);
      key.castShadow = true;
      key.shadow.mapSize.set(2048, 2048);
      const sh = def.shadow || 6;
      Object.assign(key.shadow.camera, { left: -sh, right: sh, top: sh, bottom: -sh, near: 0.5, far: 40 });
      key.shadow.bias = -0.0004;
      key.shadow.radius = 4;
      scene.add(key);
      const rim = new T.DirectionalLight(C3.accentL, envTex ? 1.2 : 0.55); rim.position.set(-6, 3, -5); scene.add(rim);
      let ground = null;
      if (def.ground !== false) {
        ground = new T.Mesh(new T.PlaneGeometry(60, 60), new T.ShadowMaterial({ opacity: SHADE }));
        ground.rotation.x = -Math.PI / 2;
        ground.receiveShadow = true;
        root.add(ground);
      }

      const instant = reduced || still;
      let t0 = null, floor = 0;   /* floor: the clock stands still before this point */
      const anims = [], labels = [];
      const api = {
        T, scene, root, camera, anims, instant, theme: TH, colors: C3,
        asset: name => ASSETS[name],
        image: name => imgReady(ASSETS[name] || name),
        canvasTexture: (w, h, draw) => canvasTex(T, w, h, draw),
        smoothEdges: (geometry, deg) => smoothEdges(T, geometry, deg),
        now: () => (t0 === null ? floor : Math.max(floor, performance.now() - t0)),
        /* part appears: 'drop' falls from above, 'grow' rises from the ground, 'scale' grows from its centre */
        enter(obj, at, kind, dur) {
          const y0 = obj.position.y, s0 = obj.scale.clone(), d = (dur || 0.7) * 1000;
          obj.visible = instant;
          anims.push(ms => {
            const x = instant ? 1 : Math.min(1, Math.max(0, (ms - at) / d));
            const e = 1 - Math.pow(1 - x, 3);
            obj.visible = x > 0;
            if (kind === 'grow') obj.scale.set(s0.x, s0.y * Math.max(0.001, e), s0.z);
            else if (kind === 'scale') obj.scale.copy(s0).multiplyScalar(Math.max(0.001, e));
            else obj.position.y = y0 + (1 - e) * 1.4;
          });
        },
        /* HTML label that follows a point of the model */
        label(html, pos, at, cls, until, obj) {
          const el = document.createElement('div');
          el.className = 'l3 ' + (cls || '');
          el.innerHTML = `<div class="in">${html}</div>`;
          el.style.opacity = '0';
          container.appendChild(el);
          labels.push({ el, pos: pos.clone(), obj: obj || null, at: instant ? 0 : at, until: until || Infinity });
        },
        /* load an embedded GLB, scale it to size, stand it on the ground */
        load(key, size, opts) {
          return new Promise(resolve => {
            parseGlb('model_' + key).then(gltf => {
              if (!gltf) { resolve(null); return; }
              const obj = gltf.scene.clone(true);   /* geometry and textures are shared, transform and materials are not */
              if (opts && opts.rotY) obj.rotation.y = opts.rotY;
              obj.updateMatrixWorld(true);
              const box = new T.Box3().setFromObject(obj);
              const dim = box.getSize(new T.Vector3());
              obj.scale.multiplyScalar(size / Math.max(dim.x, dim.y, dim.z));
              box.setFromObject(obj);
              const c = box.getCenter(new T.Vector3());
              obj.position.x -= c.x; obj.position.z -= c.z; obj.position.y -= box.min.y;
              obj.updateMatrixWorld(true);
              obj.traverse(o => {
                if (!o.isMesh) return;
                o.material = Array.isArray(o.material) ? o.material.map(m => m.clone()) : o.material.clone();   /* own copy: the build-up state sits on the material. Sharing it made models vanish on a second visit. */
                o.castShadow = true; o.receiveShadow = true;
              });
              const holder = new T.Group();
              holder.add(obj);
              resolve(holder);
            });
          });
        },
        solid(geo, color, edge, mat) {
          const mesh = new T.Mesh(geo, new T.MeshStandardMaterial(Object.assign({ color, roughness: 0.7, metalness: 0.1 }, mat || {})));
          const lines = new T.LineSegments(new T.EdgesGeometry(geo, 25), new T.LineBasicMaterial({ color: edge || C3.line2 }));
          mesh.add(lines);
          return mesh;
        },
      };
      /* ---------- Pixel build-up: the finished model is assembled by pixels ----------
         Points in the model's own colours lie on its surface. A front runs through the model, the points settle there,
         and right behind it the real model appears with a pixelated edge.
         A click on the model sends the same wave out from the point that was hit. */
      const pickables = [], builds = [], texCache = new Map();
      const projScale = () => H / (2 * Math.tan(T.MathUtils.degToRad(camera.fov) / 2));
      const texData = tex => {
        if (!tex || !tex.image) return null;
        if (texCache.has(tex)) return texCache.get(tex);
        let d = null;
        try {
          const img = tex.image, c = document.createElement('canvas');
          c.width = img.width; c.height = img.height;
          const g = c.getContext('2d', { willReadFrequently: true });
          g.drawImage(img, 0, 0);
          d = { w: c.width, h: c.height, px: g.getImageData(0, 0, c.width, c.height).data, flip: tex.flipY };
        } catch (e) { d = null; }
        texCache.set(tex, d);
        return d;
      };
      /* build-up modes (uMode):  0 wave from the origin   1 rain: pixels fall from above   2 vortex around the model
         3 print: layer by layer   4 stream: pixels arrive in an arc from one direction   5 gather: from everywhere */
      const PIX_VS = `
        attribute vec3 aNormal; attribute vec3 aColor; attribute vec3 aRand;
        uniform float uTime, uSpeed, uSize, uScale, uFly, uBig; uniform int uMode; uniform bool uFlat; uniform vec4 uAxis; uniform vec3 uOrigin, uLight, uFrom, uMid;
        uniform vec4 uWaves[6];   /* xyz origin, w time since start */
        varying vec3 vColor; varying float vAlpha;
        void main() {
          float way = uFlat ? dot(position, uAxis.xyz) - uAxis.w : distance(position, uOrigin);
          float tt = uTime - way / uSpeed - aRand.x * (uMode == 0 ? 220.0 : uFly * 0.32);
          float k = clamp(tt / uFly, 0.0, 1.0), e = 1.0 - pow(1.0 - k, 3.0), r = 1.0 - e, glow = 0.0;
          vec3 p = position;
          float a1 = k > 0.0 ? 1.0 - smoothstep(0.55, 1.0, k) : 0.0, pop = 0.0;
          if (uMode == 0) pop = k > 0.0 ? sin(k * 3.14159) : 0.0;
          else {
            vec3 q = aRand * 2.0 - 1.0;
            if (uMode == 1) p += vec3(q.y * 0.25, 1.15 + 0.5 * aRand.z, q.z * 0.25) * uBig * (1.0 - k * k) ;
            else if (uMode == 2) {
              float an = r * (2.6 + 1.2 * aRand.y), cs = cos(an), sn = sin(an); vec3 d = p - uMid;
              d.xz = mat2(cs, sn, -sn, cs) * d.xz * (1.0 + r * (1.3 + 0.9 * aRand.z)); d.y += r * q.y * 0.45 * uBig; p = uMid + d;
            }
            else if (uMode == 3) { p += (aNormal * (0.10 + 0.22 * aRand.y) + vec3(q.y, 0.35 * aRand.z, q.z) * 0.10) * uBig * r; glow = 1.0 - smoothstep(0.0, 0.5, k); }
            else if (uMode == 4) {
              vec3 f = uFrom + vec3(q.y * 0.12, q.z * 0.22, q.x * 0.12) * uBig;
              p = mix(f, p, e) + vec3(0.0, sin(e * 3.14159) * (0.09 + 0.14 * aRand.y) * uBig, sin(e * 3.14159) * q.z * 0.2 * uBig);
            }
            else p += normalize(q + 0.001) * (0.9 + 0.7 * aRand.y) * uBig * r;
            a1 = k > 0.0 ? smoothstep(0.0, 0.18, k) * (1.0 - smoothstep(uFly + 30.0, uFly + 190.0, tt)) : 0.0;
          }
          float a2 = 0.0, kw = 0.0;
          for (int i = 0; i < 6; i++) {
            if (uWaves[i].w < 0.0) continue;
            float ki = clamp((uWaves[i].w - distance(position, uWaves[i].xyz) / uSpeed - aRand.x * 120.0) / 520.0, 0.0, 1.0);
            float ai = ki > 0.0 && ki < 1.0 ? sin(ki * 3.14159) : 0.0;
            if (ai > a2) { a2 = ai; kw = ki; }
          }
          pop = max(pop, a2);
          p += aNormal * pop * max(uSize, uBig * 0.0035) * (4.0 + 6.0 * aRand.x);
          vec4 mv = modelViewMatrix * vec4(p, 1.0);
          gl_Position = projectionMatrix * mv;
          float alpha = max(a1, a2);
          gl_PointSize = alpha > 0.001 ? max(1.0, uSize * uScale / -mv.z * (uMode == 0 ? 0.6 + 0.4 * max(k, kw) : 1.0)) : 0.0;
          float sh = 0.62 + 0.38 * max(dot(aNormal, uLight), 0.0);
          vColor = min(aColor * sh + pop * 0.2 + glow * ${glv(TH.accent, 0.65)}, 1.0);
          vAlpha = alpha;
        }`;
      const PIX_FS = `
        varying vec3 vColor; varying float vAlpha;
        void main() { if (vAlpha < 0.01) discard; gl_FragColor = vec4(vColor, vAlpha); }`;

      api.assemble = (obj, opts) => {
        opts = opts || {};
        obj.traverse(o => { if (o.isMesh) pickables.push(o); });
        root.updateMatrixWorld(true);
        const slot = builds.length, known = (def.samples || (def.samples = []))[slot];   /* reuse the samples of the first visit */
        const inv = new T.Matrix4().copy(obj.matrixWorld).invert();
        const tris = [], meshes = [];
        let total = 0;
        const A = new T.Vector3(), B = new T.Vector3(), Cc = new T.Vector3(), e1 = new T.Vector3(), e2 = new T.Vector3();
        obj.traverse(o => {
          if (!o.isMesh || !o.geometry || !o.geometry.attributes.position) return;
          meshes.push(o);
          if (known) return;
          const g = o.geometry, pos = g.attributes.position, uv = g.attributes.uv, idx = g.index;
          const m = new T.Matrix4().multiplyMatrices(inv, o.matrixWorld);
          const mat = Array.isArray(o.material) ? o.material[0] : o.material;
          const base = mat.color ? mat.color.clone().convertLinearToSRGB() : new T.Color(1, 1, 1);
          const td = mat.map ? texData(mat.map) : null;
          const n = idx ? idx.count / 3 : pos.count / 3;
          for (let t = 0; t < n; t++) {
            const ia = idx ? idx.getX(t * 3) : t * 3, ib = idx ? idx.getX(t * 3 + 1) : t * 3 + 1, ic = idx ? idx.getX(t * 3 + 2) : t * 3 + 2;
            A.fromBufferAttribute(pos, ia).applyMatrix4(m);
            B.fromBufferAttribute(pos, ib).applyMatrix4(m);
            Cc.fromBufferAttribute(pos, ic).applyMatrix4(m);
            const area = e1.subVectors(B, A).cross(e2.subVectors(Cc, A)).length() / 2;
            if (!(area > 0)) continue;
            total += area;
            tris.push({ a: A.clone(), b: B.clone(), c: Cc.clone(), cum: total, ids: [ia, ib, ic], uv, base, td, basic: !!mat.isMeshBasicMaterial });
          }
        });
        if ((!tris.length && !known) || instant) return;

        /* choose the point size so that a pixel is about px screen pixels wide */
        const camDist = camera.position.length();
        const px = (opts.px || 5) * camDist / projScale();
        const N = known ? known.N : Math.min(opts.count || 24000, Math.max(3000, Math.round(total / (px * px) * (opts.mode ? 1.25 : 0.8))));
        const P = known ? known.P : new Float32Array(N * 3), NR = known ? known.NR : new Float32Array(N * 3), CO = known ? known.CO : new Float32Array(N * 3), RA = known ? known.RA : new Float32Array(N * 3);
        const p = new T.Vector3(), nrm = new T.Vector3(), col = new T.Color(), tc = new T.Color();
        const bb = known ? known.bb : new T.Box3();
        let skips = 0;
        for (let i = 0; i < N && !known; i++) {
          const r = Math.random() * total;
          let lo = 0, hi = tris.length - 1;
          while (lo < hi) { const mid = (lo + hi) >> 1; if (tris[mid].cum < r) lo = mid + 1; else hi = mid; }
          const tr = tris[lo];
          let u = Math.random(), v = Math.random();
          if (u + v > 1) { u = 1 - u; v = 1 - v; }
          const w = 1 - u - v;
          p.copy(tr.a).multiplyScalar(w).addScaledVector(tr.b, u).addScaledVector(tr.c, v);
          nrm.crossVectors(e1.subVectors(tr.b, tr.a), e2.subVectors(tr.c, tr.a)).normalize();
          col.copy(tr.base);
          if (tr.td && tr.uv) {
            const ua = tr.uv, [i0, i1, i2] = tr.ids;
            let tu = ua.getX(i0) * w + ua.getX(i1) * u + ua.getX(i2) * v;
            let tv = ua.getY(i0) * w + ua.getY(i1) * u + ua.getY(i2) * v;
            tu -= Math.floor(tu); tv -= Math.floor(tv);
            if (tr.td.flip) tv = 1 - tv;
            const x = Math.min(tr.td.w - 1, Math.floor(tu * tr.td.w)), y = Math.min(tr.td.h - 1, Math.floor(tv * tr.td.h));
            const kk = (y * tr.td.w + x) * 4;
            if (tr.td.px[kk + 3] < 100 && skips++ < N * 3) { i--; continue; }
            tc.setRGB(tr.td.px[kk] / 255, tr.td.px[kk + 1] / 255, tr.td.px[kk + 2] / 255);
            if (tr.basic) col.copy(tc); else col.copy(tc).multiply(tr.base);
          }
          P.set([p.x, p.y, p.z], i * 3);
          NR.set([nrm.x, nrm.y, nrm.z], i * 3);
          CO.set([col.r, col.g, col.b], i * 3);
          RA[i * 3] = Math.random(); RA[i * 3 + 1] = Math.random(); RA[i * 3 + 2] = Math.random();
          bb.expandByPoint(p);
        }
        if (!known) def.samples[slot] = { N, P, NR, CO, RA, bb };
        const rel = opts.rel || [0.5, 0.5, 1];
        const originL = new T.Vector3(
          bb.min.x + (bb.max.x - bb.min.x) * rel[0], bb.min.y + (bb.max.y - bb.min.y) * rel[1], bb.min.z + (bb.max.z - bb.min.z) * rel[2]);
        let maxD = 0;
        const MODE = { wave: 0, rain: 1, vortex: 2, print: 3, stream: 4, gather: 5 }[opts.mode || 'wave'] || 0, fly = opts.fly || (MODE ? 900 : 600);
        const big = bb.getSize(new T.Vector3()).length();
        let axis = null;
        if (opts.axis) {   /* front runs as a plane through the model instead of a sphere from the origin */
          axis = new T.Vector3(...opts.axis).normalize();
          let lo = 1e9;
          for (let i = 0; i < N; i++) { const v = P[i * 3] * axis.x + P[i * 3 + 1] * axis.y + P[i * 3 + 2] * axis.z; lo = Math.min(lo, v); maxD = Math.max(maxD, v); }
          maxD -= lo; axis.lo = lo;
        } else for (let i = 0; i < N; i++) maxD = Math.max(maxD, Math.hypot(P[i * 3] - originL.x, P[i * 3 + 1] - originL.y, P[i * 3 + 2] - originL.z));
        const speed = maxD / (opts.dur || 1500), lag = MODE ? fly * 1.18 : 350;
        const geo = new T.BufferGeometry();
        geo.setAttribute('position', new T.BufferAttribute(P, 3));
        geo.setAttribute('aNormal', new T.BufferAttribute(NR, 3));
        geo.setAttribute('aColor', new T.BufferAttribute(CO, 3));
        geo.setAttribute('aRand', new T.BufferAttribute(RA, 3));
        const U = {
          uTime: { value: -1 }, uOrigin: { value: originL }, uSpeed: { value: speed },
          uMode: { value: MODE }, uFlat: { value: !!axis }, uFly: { value: fly }, uBig: { value: big }, uMid: { value: bb.getCenter(new T.Vector3()) },
          uAxis: { value: axis ? new T.Vector4(axis.x, axis.y, axis.z, axis.lo) : new T.Vector4(0, 0, 0, 0) },
          uFrom: { value: new T.Vector3(...(opts.from || [0, 0, 0])) },
          uWaves: { value: Array.from({ length: 6 }, () => new T.Vector4(0, 0, 0, -1)) },
          uSize: { value: px }, uScale: { value: projScale() * renderer.getPixelRatio() },
          uLight: { value: new T.Vector3(0.45, 0.8, 0.5).normalize() },
        };
        const pts = new T.Points(geo, new T.ShaderMaterial({ uniforms: U, vertexShader: PIX_VS, fragmentShader: PIX_FS, transparent: true, depthWrite: false }));
        pts.frustumCulled = false;
        obj.add(pts);

        /* reveal the real model only behind the front, with a pixelated edge */
        const R = { uOriginW: { value: new T.Vector3() }, uAxisW: { value: new T.Vector3() }, uFront: { value: -1 }, uEdge: { value: Math.max(0.15, maxD * (MODE ? 0.14 : 0.07)) } };
        const depthMat = new T.MeshDepthMaterial({ depthPacking: T.RGBADepthPacking });
        meshes.forEach(o => {
          o.customDepthMaterial = depthMat;   /* the shadow grows pixel by pixel too, instead of popping in at the end */
          [depthMat].concat(o.material).forEach(mat => {
            mat.onBeforeCompile = sh => {
              Object.assign(sh.uniforms, R);
              sh.vertexShader = 'varying vec3 vRevealPos;\n' + sh.vertexShader.replace('#include <project_vertex>',
                '#include <project_vertex>\n  vRevealPos = (modelMatrix * vec4(transformed, 1.0)).xyz;');
              sh.fragmentShader = 'uniform vec3 uOriginW; uniform vec3 uAxisW; uniform float uFront; uniform float uEdge; varying vec3 vRevealPos;\n'
                + sh.fragmentShader.replace('#include <clipping_planes_fragment>', `{
    float rd = dot(uAxisW, uAxisW) > 0.5 ? dot(vRevealPos - uOriginW, uAxisW) : distance(vRevealPos, uOriginW);
    if (rd > uFront) discard;
    if (rd > uFront - uEdge) {
      float rnd = fract(sin(dot(floor(gl_FragCoord.xy / 4.0), vec2(12.9898, 78.233))) * 43758.5453);
      if (rnd < (rd - (uFront - uEdge)) / uEdge) discard;
    }
  }
  #include <clipping_planes_fragment>`);
            };
            mat.customProgramCacheKey = () => 'pixel-reveal';
            mat.needsUpdate = true;
          });
        });
        const b = { U, R, originL, space: obj, start: opts.delay || 0, start0: opts.delay || 0, waves: U.uWaves.value.map(() => ({ at: 0, dur: 0 })), speed, size: bb, done: false };
        builds.push(b);
        anims.push(ms => {
          const t = ms - b.start;
          U.uTime.value = t;
          b.waves.forEach((w, i) => { if (w.dur && ms - w.at > w.dur) w.dur = 0; U.uWaves.value[i].w = w.dur ? ms - w.at : -1; });
          if (axis) { R.uOriginW.value.copy(axis).multiplyScalar(axis.lo).applyMatrix4(obj.matrixWorld); R.uAxisW.value.copy(axis).transformDirection(obj.matrixWorld); }
          else R.uOriginW.value.copy(originL).applyMatrix4(obj.matrixWorld);
          if (!b.done) {
            R.uFront.value = (t - lag) * speed;
            if (R.uFront.value > maxD + R.uEdge.value + 0.05) {
              b.done = true;
              b.doneAt = ms;
              R.uFront.value = 1e9;
            }
          }
        });
        return b;
      };
      const ray = new T.Raycaster(), ndc = new T.Vector2();
      api.waveAt = (clientX, clientY) => {
        const r = container.getBoundingClientRect();
        ndc.set(((clientX - r.left) / r.width * W + V.l) / V.w * 2 - 1, -(((clientY - r.top) / r.height * H + V.t) / V.h) * 2 + 1);
        ray.setFromCamera(ndc, camera);
        const hit = ray.intersectObjects(pickables, false)[0];
        if (!hit) return false;
        if (!(api.onHit && api.onHit(hit))) api.wave(hit.point);
        return true;
      };
      /* pixel wave from a point in space. Up to six run at once, a new click never cuts one off. */
      api.wave = (v, only) => builds.forEach(b => {
        if (only && b.space !== only) return;
        const i = b.waves.findIndex(w => !w.dur);
        if (i < 0) return;
        const o = b.space.worldToLocal(v.clone()), lo = b.size.min, hi = b.size.max;
        const far = Math.hypot(Math.max(o.x - lo.x, hi.x - o.x), Math.max(o.y - lo.y, hi.y - o.y), Math.max(o.z - lo.z, hi.z - o.z));
        b.waves[i] = { at: api.now(), dur: far / b.speed + 660 };
        b.U.uWaves.value[i].set(o.x, o.y, o.z, 0);
      });
      /* point in space (world) to slide coordinates (stage pixels) */
      api.toStage = v => {
        const p = v.clone().project(camera);
        const b = toBox(p);
        return { x: b.x + X0, y: b.y + Y0 };
      };
      let usesCloud = false;
      api.cloud = () => { usesCloud = true; return cloudEngine(); };
      const ready = Promise.resolve(def.build(api));

      let mx = 0, my = 0, rx = 0, ry = 0, dead = false, raf = 0;
      const onMove = e => {
        const r = container.getBoundingClientRect();
        mx = (e.clientX - r.left) / r.width - 0.5;
        my = (e.clientY - r.top) / r.height - 0.5;
      };
      const onLeave = () => { mx = 0; my = 0; };
      const onClick = e => { if (api.waveAt(e.clientX, e.clientY)) e.stopPropagation(); };
      container.addEventListener('pointermove', onMove);
      container.addEventListener('pointerleave', onLeave);
      container.addEventListener('click', onClick);
      const v = new T.Vector3();
      const tick = ms => {
        rx += (my * (def.tiltY || 0.2) - rx) * 0.06;
        ry += (mx * (def.tiltX || 0.5) - ry) * 0.06;
        const sway = instant ? 0 : Math.sin(ms / 3400) * 0.05;
        root.rotation.set(rx, (def.yaw || 0) + ry + sway, 0);
        root.updateMatrixWorld();
        anims.forEach(a => a(ms));
        if (ground && builds.length) ground.material.opacity = instant ? SHADE : SHADE * Math.min(1, Math.max(0, (ms - builds[0].start - 250) / 900));
        renderer.toneMappingExposure = def.exposure || 1;
        renderer.render(scene, camera);
        labels.forEach(l => {
          v.copy(l.pos).applyMatrix4((l.obj || root).matrixWorld).project(camera);
          const b = toBox(v);
          l.el.style.transform = `translate(${b.x.toFixed(1)}px,${b.y.toFixed(1)}px)`;
          l.el.style.opacity = ms >= l.at && ms < l.until ? '1' : '0';
        });
      };
      const fit = () => {   /* adapt resolution to window and machine */
        const q = Math.round(ratio() * 100) / 100;
        if (R.ratio !== q) { R.ratio = q; renderer.setDrawingBufferSize(1920, 1080, q); }
        /* lower resolution = fill only part of the canvas and stretch it with CSS. Never allocates memory mid-motion. */
        const f = R.quality;
        renderer.setViewport(0, 1080 * (1 - f), 1920 * f, 1080 * f);
        renderer.domElement.style.transformOrigin = '0 0';
        renderer.domElement.style.transform = f < 1 ? `scale(${1 / f})` : '';
        builds.forEach(b => { b.U.uScale.value = projScale() * renderer.getPixelRatio() * f; });
      };
      const copyTo = g => { const c = renderer.domElement, f = R.quality; g.drawImage(c, 0, 0, c.width * f, c.height * f, X0 - V.l, Y0 - V.t, V.w, V.h); };
      let lastMs = 0, lastNow = 0, slow = 16, seen = 0;
      const me = {
        attach() {
          if (R.owner && R.owner !== me) R.owner.release();
          R.owner = me;
          renderer.domElement.style.cssText = `position:absolute;left:${-V.l}px;top:${-V.t}px;width:${V.w}px;height:${V.h}px;display:block;pointer-events:none`;
          fit();
          if (renderer.domElement.parentNode !== container) container.appendChild(renderer.domElement);
          container.classList.add('three-active');
        },
        release() { cancelAnimationFrame(raf); raf = 0; container.classList.remove('three-active'); },
        redraw() { tick(lastMs); },
        fit,
      };
      const frame = now => {
        raf = 0;
        if (dead || R.owner !== me) return;
        lastMs = Math.max(floor, now - t0);
        tick(lastMs);
        /* if the machine cannot keep up (steadily below about 35 fps), lower the resolution */
        const gap = now - lastNow; lastNow = now;
        if (gap < 250) slow += (gap - slow) * 0.08;
        if (++seen > 70 && slow > 34 && R.quality > 0.72 && !instant && !trans) { R.quality *= 0.85; R.drops++; fit(); seen = 0; slow = 16; }
        raf = requestAnimationFrame(frame);
      };
      const settle = on => builds.forEach(b => { b.start = on ? -1e6 : b.start0; b.done = false; b.R.uFront.value = -1; });
      return {
        ready,
        /* how: { lead } build-up starts after lead ms, or { built, land } the model already stands and continues from land ms */
        start(how) {
          if (t0 !== null) return;
          how = how || {};
          if (usesCloud) cloudEngine().fit();
          const go = performance.now();
          if (instant) { floor = 0; t0 = go - 30000; }
          else if (how.built) { settle(true); floor = def.at || 0; t0 = go + (how.land || 0) - floor; }
          else t0 = go + (how.lead || 0);
          me.attach();
          ready.then(() => { if (dead || R.owner !== me) return; if (!instant && !how.built) t0 = Math.max(t0, performance.now()); fit(); lastNow = performance.now(); raf = requestAnimationFrame(frame); });
        },
        /* draw the current image of the scene into a slide picture (1920 x 1080) */
        stamp(g) { if (R.owner === me && builds.length) { tick(lastMs); copyTo(g); } if (usesCloud && cloudOne) cloudOne.stamp(g); },
        pause() { cancelAnimationFrame(raf); raf = 0; if (R.owner === me) R.owner = null; if (usesCloud) cloudEngine().stop(); },
        /* draw once unseen: compile shaders, upload textures. The running scene paints over it right away. */
        warm() { if (dead || t0 !== null) return; renderer.toneMappingExposure = def.exposure || 1; root.updateMatrixWorld(); renderer.render(scene, camera); if (usesCloud) cloudEngine(); if (R.owner) R.owner.redraw(); },
        /* picture of the finished model at its place on the slide, the target of a morph */
        portrait() {
          if (dead || t0 !== null || !builds.length) return null;
          const was = R.owner;
          settle(true); floor = def.at || 0;
          R.owner = null; fit();
          tick(floor);
          const c = document.createElement('canvas'); c.width = 1920; c.height = 1080;
          const g = c.getContext('2d', { alpha: false }); g.fillStyle = BG; g.fillRect(0, 0, 1920, 1080);
          copyTo(g);
          settle(false); floor = 0; tick(0);
          if (was) { was.attach(); was.redraw(); }
          return c;
        },
        destroy() {
          if (dead) return;
          dead = true;
          if (R.owner === me) { R.owner = null; renderer.domElement.remove(); container.classList.remove('three-active'); }
          cancelAnimationFrame(raf);
          container.removeEventListener('pointermove', onMove);
          container.removeEventListener('pointerleave', onLeave);
          container.removeEventListener('click', onClick);
          labels.forEach(l => l.el.remove());
          /* geometry and textures stay for the next visit, only own things are released */
          scene.traverse(o => {
            if (o.isPoints) o.geometry.dispose();
            if (o.material) [].concat(o.material).forEach(m => { if (m.map && m.map.isCanvasTexture) m.map.dispose(); });
          });
        },
      };
    },
  };

  /* shade surfaces smoothly, only edges above the limit angle stay hard (makes low-poly models look much better) */
  function smoothEdges(T, geometry, deg) {
    const geo = geometry.index ? geometry.toNonIndexed() : geometry.clone();
    const pos = geo.attributes.position, cnt = pos.count, lim = Math.cos(deg * Math.PI / 180), map = new Map(), faces = [];
    const A = new T.Vector3(), B = new T.Vector3(), C = new T.Vector3();
    const key = i => [pos.getX(i), pos.getY(i), pos.getZ(i)].map(v => Math.round(v * 2000)).join();
    for (let i = 0; i < cnt; i += 3) {
      A.fromBufferAttribute(pos, i); B.fromBufferAttribute(pos, i + 1); C.fromBufferAttribute(pos, i + 2);
      const n = new T.Vector3().crossVectors(B.sub(A), C.sub(A)), area = n.length();
      faces.push({ n: area ? n.divideScalar(area) : n, area });
      for (let k = 0; k < 3; k++) { const h = key(i + k); if (!map.has(h)) map.set(h, []); map.get(h).push(i / 3); }
    }
    const out = new Float32Array(cnt * 3);
    for (let i = 0; i < cnt; i++) {
      const f = faces[Math.floor(i / 3)], sum = new T.Vector3();
      map.get(key(i)).forEach(j => { if (faces[j].n.dot(f.n) >= lim) sum.addScaledVector(faces[j].n, faces[j].area); });
      sum.normalize().toArray(out, i * 3);
    }
    geo.setAttribute('normal', new T.BufferAttribute(out, 3));
    return geo;
  }
  /* Smoke across the whole window: a small fluid simulation (stable fluids, WebGL2). Velocity 256 x 144, density 480 x 270,
     shown in 4 px pixels. All numbers in stage pixels (slide = 1920 x 1080, y down).
     jet()   exhaust: blow smoke in along a line            fill()  the same smoke slowly swells over the whole slide
     push()  displace air, e.g. by a moving vehicle         clear() wind from the left blows it away */
  const SPLATS = 24;
  const FLUID = {
    vs: `#version 300 es
      in vec2 p; void main() { gl_Position = vec4(p, 0.0, 1.0); }`,
    head: `#version 300 es
      precision highp float; precision highp sampler2D;
      out vec4 o; uniform vec2 uRes, uDom; uniform float uDt;
      `,
    /* sources: line A, radius/velocity/weight B, density/brightness/growth C */
    splat: `uniform sampler2D uX; uniform vec4 uA[${SPLATS}], uB[${SPLATS}], uC[${SPLATS}]; uniform int uN; uniform bool uDye;
      void main() {
        vec2 uv = gl_FragCoord.xy / uRes, p = uv * uDom; vec4 x = texture(uX, uv);
        for (int i = 0; i < uN; i++) {
          vec2 a = uA[i].xy, d = uA[i].zw - a; float t = clamp(dot(p - a, d) / max(dot(d, d), 1.0), 0.0, 1.0);
          vec2 e = (p - a - d * t) / uB[i].x; float g = exp(-dot(e, e));
          if (uDye) { x.r += uC[i].x * g; x.g += uC[i].x * uC[i].y * g; }
          else { x.xy = mix(x.xy, uB[i].yz, clamp(g * uB[i].w, 0.0, 1.0)); x.z += uC[i].z * g; }
        }
        o = x;
      }`,
    advect: `uniform sampler2D uX, uV; uniform float uLoss, uFront; uniform bool uDye;
      void main() {
        vec2 uv = gl_FragCoord.xy / uRes, v = texture(uV, uv).xy;
        vec2 q = uv - uDt * v / uDom;
        vec4 x = texture(uX, q);
        if (uDye && (q.x < 0.0)) x = vec4(0.0);                                  /* clear air flows in from the left */
        x *= 1.0 / (1.0 + uLoss * uDt);
        if (uDye) x *= 1.0 - clamp(uDt * 7.0, 0.0, 1.0) * smoothstep(0.0, 0.45, uFront - uv.x - 0.10 * x.r - 0.10 * x.g);
        else x.z *= 1.0 / (1.0 + 7.0 * uDt);
        o = x;
      }`,
    /* amplify swirls, smoke rises, wind */
    force: `uniform sampler2D uX, uD; uniform float uWind, uT;
      float curl(vec2 u, vec2 h) { return 0.5 * (texture(uX, u + vec2(h.x, 0)).y - texture(uX, u - vec2(h.x, 0)).y - texture(uX, u + vec2(0, h.y)).x + texture(uX, u - vec2(0, h.y)).x); }
      void main() {
        vec2 h = 1.0 / uRes, uv = gl_FragCoord.xy * h; vec4 x = texture(uX, uv);
        float c = curl(uv, h);
        vec2 f = vec2(abs(curl(uv + vec2(0, h.y), h)) - abs(curl(uv - vec2(0, h.y), h)), -abs(curl(uv + vec2(h.x, 0), h)) + abs(curl(uv - vec2(h.x, 0), h)));
        f = f / (length(f) + 1.0) * c;
        x.xy += f * 30.0 * uDt;
        float d = texture(uD, uv).r;
        x.y -= uDt * 120.0 * min(d, 1.2) * (1.0 - 0.8 * step(0.001, uWind));
        vec2 w = vec2(1.0 + 0.35 * sin(uv.y * 9.0 + uT * 1.7) + 0.2 * sin(uv.y * 23.0 - uT * 2.3), 0.22 * sin(uv.x * 7.0 - uT * 3.0)) * uWind;
        if (uWind > 0.0) x.xy += (w - x.xy) * min(1.0, uDt * 2.2);
        o = x;
      }`,
    div: `uniform sampler2D uX;
      void main() {
        vec2 h = 1.0 / uRes, uv = gl_FragCoord.xy * h;
        o = vec4(0.5 * (texture(uX, uv + vec2(h.x, 0)).x - texture(uX, uv - vec2(h.x, 0)).x + texture(uX, uv + vec2(0, h.y)).y - texture(uX, uv - vec2(0, h.y)).y) - texture(uX, uv).z, 0, 0, 1);
      }`,
    press: `uniform sampler2D uX, uV;
      void main() {
        vec2 h = 1.0 / uRes, uv = gl_FragCoord.xy * h;
        vec4 s = vec4(texture(uX, uv + vec2(h.x, 0)).r, texture(uX, uv - vec2(h.x, 0)).r, texture(uX, uv + vec2(0, h.y)).r, texture(uX, uv - vec2(0, h.y)).r);
        if (uv.x < h.x || uv.y < h.y || uv.x > 1.0 - h.x || uv.y > 1.0 - h.y) { o = vec4(0.0); return; }   /* open border: smoke may leave */
        o = vec4((s.x + s.y + s.z + s.w - texture(uV, uv).r) * 0.25, 0, 0, 1);
      }`,
    grad: `uniform sampler2D uX, uV;
      void main() {
        vec2 h = 1.0 / uRes, uv = gl_FragCoord.xy * h; vec4 x = texture(uV, uv);
        x.xy -= 0.5 * vec2(texture(uX, uv + vec2(h.x, 0)).r - texture(uX, uv - vec2(h.x, 0)).r, texture(uX, uv + vec2(0, h.y)).r - texture(uX, uv - vec2(0, h.y)).r);
        o = x;
      }`,
    show: `uniform sampler2D uX; uniform float uT;
      vec2 h2(vec2 p) { p = vec2(dot(p, vec2(127.1, 311.7)), dot(p, vec2(269.5, 183.3))); return -1.0 + 2.0 * fract(sin(p) * 43758.5453); }
      float gn(vec2 p) {
        vec2 i = floor(p), f = fract(p), u = f * f * (3.0 - 2.0 * f);
        return mix(mix(dot(h2(i), f), dot(h2(i + vec2(1, 0)), f - vec2(1, 0)), u.x), mix(dot(h2(i + vec2(0, 1)), f - vec2(0, 1)), dot(h2(i + vec2(1, 1)), f - vec2(1, 1)), u.x), u.y) * 1.5;
      }
      float bayer(vec2 c) {
        vec2 a = mod(c, 4.0), hi = floor(a / 2.0), lo = mod(a, 2.0);
        return (4.0 * mod(2.0 * lo.x + 3.0 * lo.y, 4.0) + mod(2.0 * hi.x + 3.0 * hi.y, 4.0) + 0.5) / 16.0;
      }
      void main() {
        vec2 c = vec2(gl_FragCoord.x, uRes.y - gl_FragCoord.y), h = 1.0 / uRes, uv = c * h;
        vec4 x = texture(uX, uv); float d = x.r;
        if (d < 0.004) { o = vec4(0.0); return; }
        float l = x.g / d;
        /* fine wisps: noise bent by the flow */
        vec2 w = uv * uDom / 1080.0 * 5.5 + vec2(l * 1.9 - uT * 0.10, d * 0.55 + uT * 0.16);
        float n = 0.5 + 0.52 * gn(w) + 0.30 * gn(w * 2.07 + 3.7 + l) + 0.18 * gn(w * 4.3 + 9.1) + 0.10 * gn(w * 8.7 + 1.9);
        #define D(a, b) (1.0 - exp(-1.3 * texture(uX, uv + vec2(a, b) * h).r))
        #define L(a, b) (texture(uX, uv + vec2(a, b) * h).g / max(texture(uX, uv + vec2(a, b) * h).r, 0.01))
        /* light from the upper left: lit edges bright, far edges dark, plus the carried brightness of every wisp */
        float lit = clamp((D(2.0, 3.0) - D(-2.0, -3.0)) * 0.8, -0.2, 0.22) + clamp((L(1.5, 2.5) - L(-1.5, -2.5)) * 1.1, -0.25, 0.25);
        float body = smoothstep(0.1, 0.9, d), a = 1.0 - exp(-3.6 * d * mix(0.30 + 1.0 * n, 1.0, body)), by = bayer(floor(c));
        float tone = clamp(0.05 + 0.55 * l + lit + (n - 0.5) * (0.25 + 0.55 * body) + 0.08 * (1.0 - uv.y) + 0.10, 0.0, 1.0);
        tone = clamp(floor(tone * 12.0 + by) / 12.0, 0.0, 1.0);
        vec3 col = tone < 0.5 ? mix(${glv(TH.bg3)}, ${glv(TH.muted, 0.65)}, tone * 2.0) : mix(${glv(TH.muted, 0.65)}, ${glv(TH.text, 0.97)}, tone * 2.0 - 1.0);
        a = mix(a, smoothstep(by * 0.9, by * 0.9 + 0.1, a), 0.55);                /* half translucent, half dithered */
        a = smoothstep(0.02, 0.94, a);
        o = vec4(col * a, a);
      }`,
  };
  let cloudOne = null;
  const cloudEngine = () => cloudOne || (cloudOne = makeCloud());
  function makeCloud() {
    const cv = document.createElement('canvas');
    /* window in stage pixels: size and offset relative to the slide */
    let DW = 1920, DH = 1080, OX = 0, OY = 0, CW = 0, CH = 0, VW = 0, VH = 0;
    cv.className = 'cloud'; cv.setAttribute('aria-hidden', 'true');
    const none = { fit() {}, stop() {}, jet() {}, push() {}, fill() {}, clear() {}, stamp() {} };
    const gl = cv.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false, depth: false, powerPreference: 'high-performance' });
    if (!gl || !(gl.getExtension('EXT_color_buffer_float') || gl.getExtension('EXT_color_buffer_half_float'))) return none;
    const shader = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) console.error(gl.getShaderInfoLog(s)); return s; };
    const vs = shader(gl.VERTEX_SHADER, FLUID.vs), P = {};
    ['splat', 'advect', 'force', 'div', 'press', 'grad', 'show'].forEach(n => {
      const pr = gl.createProgram(), u = {};
      gl.attachShader(pr, vs); gl.attachShader(pr, shader(gl.FRAGMENT_SHADER, FLUID.head + FLUID[n]));
      gl.bindAttribLocation(pr, 0, 'p'); gl.linkProgram(pr);
      P[n] = { pr, u: k => (k in u ? u[k] : (u[k] = gl.getUniformLocation(pr, k))) };
    });
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    const target = (w, h) => {
      const tex = gl.createTexture(), fb = gl.createFramebuffer();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
      [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]].forEach(([k, v]) => gl.texParameteri(gl.TEXTURE_2D, k, v));
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      return { tex, fb, w, h };
    };
    const pair = (w, h) => ({ a: target(w, h), b: target(w, h), swap() { const t = this.a; this.a = this.b; this.b = t; } });
    let vel, dye, prs, dv;
    const free = t => { gl.deleteTexture(t.tex); gl.deleteFramebuffer(t.fb); };
    const empty = () => { gl.clearColor(0, 0, 0, 0); [vel.a, vel.b, dye.a, dye.b, prs.a, prs.b, { fb: null }].forEach(t => { gl.bindFramebuffer(gl.FRAMEBUFFER, t.fb); gl.clear(gl.COLOR_BUFFER_BIT); }); };
    const fit = () => {
      const box = stage.getBoundingClientRect(), k = 1920 / box.width, w = Math.round(innerWidth * k / 4), h = Math.round(innerHeight * k / 4);
      DW = innerWidth * k; DH = innerHeight * k; OX = box.left * k; OY = box.top * k;
      if (w !== CW || h !== CH) {
        if (vel) [vel.a, vel.b, dye.a, dye.b, prs.a, prs.b, dv].forEach(free);
        CW = w; CH = h; VW = Math.round(DW / 7.5); VH = Math.round(DH / 7.5);
        cv.width = CW; cv.height = CH;
        vel = pair(VW, VH); dye = pair(CW, CH); prs = pair(VW, VH); dv = target(VW, VH);
      }
      empty();
    };
    /* one simulation pass: program, target, textures, values */
    const pass = (name, to, texs, vals) => {
      const p = P[name];
      gl.useProgram(p.pr);
      gl.bindFramebuffer(gl.FRAMEBUFFER, to ? to.fb : null);
      const w = to ? to.w : CW, h = to ? to.h : CH;
      gl.viewport(0, 0, w, h); gl.uniform2f(p.u('uRes'), w, h); gl.uniform2f(p.u('uDom'), DW, DH);
      Object.keys(texs).forEach((k, i) => { gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, texs[k].tex); gl.uniform1i(p.u(k), i); });
      Object.keys(vals || {}).forEach(k => gl.uniform1f(p.u(k), vals[k]));
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    document.body.appendChild(cv);
    fit();

    const ss = x => { x = Math.min(1, Math.max(0, x)); return x * x * (3 - 2 * x); };
    const A = new Float32Array(SPLATS * 4), B = new Float32Array(SPLATS * 4), C = new Float32Array(SPLATS * 4);
    let ops = [], bursts = [], clearAt = null, OUT = 2200, raf = 0, last = 0, quiet = 0, mean = 16, heavy = false;
    const splat = (list, dt) => {
      for (let o = 0; o < list.length; o += SPLATS) {
        const part = list.slice(o, o + SPLATS);
        part.forEach((s, i) => {
          A.set([s.ax + OX, s.ay + OY, s.bx + OX, s.by + OY], i * 4); B.set([s.r, s.vx || 0, s.vy || 0, s.w || 0], i * 4);
          C.set([(s.d || 0) * dt, s.l === undefined ? 0.6 : s.l, (s.grow || 0) * dt, 0], i * 4);
        });
        [[vel, 0], [dye, 1]].forEach(([t, isDye]) => {
          const p = P.splat;
          gl.useProgram(p.pr);
          gl.uniform4fv(p.u('uA'), A); gl.uniform4fv(p.u('uB'), B); gl.uniform4fv(p.u('uC'), C); gl.uniform1i(p.u('uN'), part.length); gl.uniform1i(p.u('uDye'), isDye);
          pass('splat', t.b, { uX: t.a }); t.swap();
        });
      }
    };
    const step = (dt, now) => {
      const list = ops.slice();
      bursts = bursts.filter(b => now < b.at + b.len);
      bursts.forEach(b => {
        if (now < b.at) return;
        const k = Math.sin(Math.PI * Math.min(1, (now - b.at) / b.len));   /* every burst swells and fades */
        list.push({ ax: b.x, ay: b.y, bx: b.x, by: b.y, r: b.r, d: b.d * k, l: b.l, grow: b.grow * k, vx: b.vx, vy: b.vy, w: 0.10 * k });
      });
      if (list.length) splat(list, dt);
      const c = clearAt === null ? 0 : (now - clearAt) / OUT;
      pass('force', vel.b, { uX: vel.a, uD: dye.a }, { uDt: dt, uWind: clearAt === null ? 0 : 1500 * ss(c / 0.45), uT: now / 1000 }); vel.swap();
      pass('div', dv, { uX: vel.a });
      for (let i = 0; i < (heavy ? 9 : 18); i++) { pass('press', prs.b, { uX: prs.a, uV: dv }); prs.swap(); }
      pass('grad', vel.b, { uX: prs.a, uV: vel.a }); vel.swap();
      gl.useProgram(P.advect.pr); gl.uniform1i(P.advect.u('uDye'), 0);
      pass('advect', vel.b, { uX: vel.a, uV: vel.a }, { uDt: dt, uLoss: 0.45, uFront: -9 }); vel.swap();
      gl.uniform1i(P.advect.u('uDye'), 1);
      pass('advect', dye.b, { uX: dye.a, uV: vel.a }, { uDt: dt, uLoss: bursts.length || clearAt !== null ? 0.06 : 0.34, uFront: clearAt === null ? -9 : -0.35 + 1.75 * ss(c * 0.98) }); dye.swap();
    };
    const halt = () => { cancelAnimationFrame(raf); raf = 0; clearAt = null; bursts = []; ops = []; empty(); };
    const loop = now => {
      raf = requestAnimationFrame(loop);
      const gap = now - last;
      if (gap < 12) return;                        /* at most about 80 steps per second */
      last = now;
      mean += (Math.min(gap, 200) - mean) * 0.1; heavy = mean > 30;   /* on slow machines compute coarser instead of stuttering */
      const time = Math.min(0.2, gap / 1000), n = Math.min(heavy ? 2 : 4, Math.ceil(time / 0.034));
      for (let i = 0; i < n; i++) step(time / n, now - gap + gap * (i + 1) / n);
      pass('show', null, { uX: dye.a }, { uT: now / 1000 });
      quiet = ops.length || bursts.length || clearAt !== null ? 0 : quiet + time;
      ops = [];
      if ((clearAt !== null && now - clearAt > OUT + 250) || quiet > 6) {   /* done: clear and stop */
        halt();
      }
    };
    const kick = () => { quiet = 0; if (!raf) { last = performance.now(); raf = requestAnimationFrame(loop); } };
    return {
      fit, stop: halt,
      /* draw the current smoke into a slide picture */
      stamp(g) { if (!raf) return; pass('show', null, { uX: dye.a }, { uT: performance.now() / 1000 }); g.imageSmoothingEnabled = false; g.drawImage(cv, -OX, -OY, DW, DH); g.imageSmoothingEnabled = true; },
      /* o: r radius, vx/vy exit velocity (px/s), w force, d density per second, l brightness 0..1, grow expansion */
      jet(p, q, o) { ops.push(Object.assign({ ax: p.x, ay: p.y, bx: q.x, by: q.y, r: 14, w: 0.5, d: 4 }, o)); kick(); },
      push(p, o) { ops.push(Object.assign({ ax: p.x, ay: p.y, bx: p.x, by: p.y, r: 120, w: 0.5, d: 0 }, o)); kick(); },
      /* wisps start along the line p-q (the wake of the vehicle) and then further and further out */
      fill(p, q, dur) {
        const now = performance.now(), NX = Math.round(DW / 135), NY = Math.round(DH / 125), R = (a, b) => a + Math.random() * (b - a);
        const all = [];
        for (let j = 0; j < NY; j++) for (let i = 0; i < NX; i++) {
          const x = (i + R(0.05, 0.95)) / NX * DW - OX, y = (j + R(0.05, 0.95)) / NY * DH - OY;
          const t = Math.min(1, Math.max(0, (x - p.x) / (q.x - p.x || 1))), dx = x - (p.x + (q.x - p.x) * t), dy = y - (p.y + (q.y - p.y) * t);
          all.push({ x, y, dx, dy, dist: Math.hypot(dx, dy) });
        }
        const max = Math.max(...all.map(b => b.dist));
        bursts = all.map(b => {
          const u = b.dist / max, n = b.dist || 1;
const spin = R(-420, 420);   /* wisps turn against each other, that makes the swirls */
          return { x: b.x, y: b.y, at: now + dur * (0.02 + 0.72 * Math.pow(u, 0.8)) + R(0, 180), len: R(650, 1050), r: R(70, 125), d: R(2.4, 4.2), l: R(0.05, 1.0), grow: R(12, 26),
            vx: b.dx / n * R(100, 320) - b.dy / n * spin, vy: b.dy / n * R(100, 320) + b.dx / n * spin - 50 };
        });
        kick();
      },
      clear(dur) { OUT = dur || OUT; clearAt = performance.now(); kick(); },
    };
  }

  const imgReady = src => new Promise(res => { if (!src) { res(null); return; } const im = new Image(); im.onload = () => res(im); im.onerror = () => res(null); im.src = src; });

  /* labels and screens as canvas textures */
  function canvasTex(T, w, h, draw) {
    const c = document.createElement('canvas');
    c.width = w; c.height = h;
    const tex = new T.CanvasTexture(c);
    tex.encoding = T.sRGBEncoding;
    tex.anisotropy = 4;
    draw(c.getContext('2d'), () => { tex.needsUpdate = true; });
    return tex;
  }

  const SCENES = window.SCENES || {};   /* scenes.js */

  const LEAD = still || reduced ? 0 : 320;   /* models start once the transition uncovers the slide */
  const pool3D = new Map(), trash = [];
  const scenesOf = i => (slides[i] ? Array.from(slides[i].querySelectorAll('.three[data-scene]')) : []);
  let enteredAt = 0;
  const build3D = i => {
    if (!pool3D.has(i) && scenesOf(i).length) pool3D.set(i, scenesOf(i).map(el => Scene3D.mount(el, SCENES[el.dataset.scene])));
    return pool3D.get(i) || [];
  };
  function mount3D(i, how) { enteredAt = performance.now(); build3D(i).forEach(h => h.start(how && how.built ? how : { lead: LEAD })); }
  function unmount3D(i) {
    const list = pool3D.get(i);
    if (!list) return;
    pool3D.delete(i);
    list.forEach(h => h.pause());   /* stop at once: the old scene must not compute during the transition */
    trash.push(list);
  }
  /* works in the background, never during a transition: release old scenes, pre-build all models one after the other */
  let primed = false;
  /* run the transition shader once unseen right at the start */
  const warmUp = () => { if (PX && !primed && !trans && PX.ready(index)) { primed = true; PX.prime(index); PX.prepare(index); } };
  function caretaker() {
    if (loading || index < 0) { setTimeout(caretaker, 500); return; }
    warmUp();
    const quiet = performance.now() - enteredAt, busy = Math.max(1500, ...scenesOf(index).map(el => (SCENES[el.dataset.scene] || {}).busy || 3500));
    const again = ms => setTimeout(caretaker, ms);
    if (trans || quiet < 1500) { again(250); return; }
    const acting = scenesOf(index).length && quiet < busy;   /* this slide's model is still moving */
    if (acting && quiet < 4300) { again(200); return; }
    if (trash.length && !acting) { trash.shift().forEach(h => h.destroy()); again(60); return; }
    const order = [index + 1, index - 1, ...slides.keys()].filter(k => k >= 0 && k < N && k !== index), next = order.find(k => scenesOf(k).length && !pool3D.has(k));
    if (nextRelief()) { again(120); return; }
    if (next !== undefined) {
      const known = scenesOf(next).every(el => (SCENES[el.dataset.scene] || {}).samples);
      if (known && acting) { again(300); return; }   /* built before: can wait until it is quiet */
      const list = build3D(next);
      Promise.all(list.map(h => h.ready)).then(() => { if (!trans) list.forEach(h => h.warm()); again(160); });
      return;
    }
    /* back to full resolution after a heavy scene, when nothing is going on */
    if (shared3D && shared3D.quality < 1 && shared3D.drops < 4 && quiet > busy) { shared3D.quality = 1; if (shared3D.owner) { shared3D.owner.fit(); shared3D.owner.redraw(); } }
    if (PX) PX.prepare(index);
    const m = Object.keys(MORPH).map(Number).find(k => k !== index && !targets.has(k));
    if (m !== undefined) morphTarget(m, true);
    again(400);
  }

  /* checklist: ticks set themselves one after the other */
  function runChecks(slide, st) {
    slide.querySelectorAll('input[data-check-at]').forEach(inp => {
      inp.checked = false;
      if (reduced) { inp.checked = true; return; }
      st.timers.push(setTimeout(() => { inp.checked = true; }, +inp.dataset.checkAt));
    });
    st.cleanups.push(() => slide.querySelectorAll('input[data-check-at]').forEach(inp => { inp.checked = true; }));
  }

  /* ---------- Slide change ---------- */
  function show(i, how) {
    if (i === index) return;
    if (index >= 0) {
      slides[index].classList.remove('active');
      slides[index].setAttribute('aria-hidden', 'true');
      unmountReliefs(index);
      unmount3D(index);
      fxLeave(index);
    }
    index = i;
    const s = slides[i];
    s.style.setProperty('--late', (how && how.late || 0) + 'ms');   /* text waits until the old slide is gone there */
    s.classList.add('active');
    s.removeAttribute('aria-hidden');
    mountReliefs(i, how);
    mount3D(i, how);
    fxEnter(i);
    progressBar.style.transform = `scaleX(${(i + 1) / N})`;
    if (index >= 0 && slidesReady) strip.mark(true);
    try { history.replaceState(null, '', '#' + (i + 1)); } catch (e) {}
    if (document.body.classList.contains('notes-open')) renderNotes();
    sendToPresenter({ type: 'slide', index: i });
  }

  /* ---------- Transitions: the old slide lies over the new one in full resolution, cut into 480 x 270 tiles.
     Every tile carries its sharp piece of the slide, so nothing changes visibly before take-off.
     data-morph: the tiles fly to where the new slide's model or relief stands, and become it.
     Otherwise data-transition decides how a slide leaves; going back plays it mirrored:
     1 wind   2 crumble   3 swirl   4 explode   6 columns   8 rows   9 stream   10 zoom
     11 scales   12 suck   13 stars   14 page ---------- */
  const KIND = { wind: 1, crumble: 2, swirl: 3, explode: 4, columns: 6, rows: 8, stream: 9, zoom: 10, scales: 11, suck: 12, stars: 13, page: 14 };
  const AUTO = ['wind', 'stream', 'explode', 'rows', 'swirl', 'columns', 'zoom', 'scales', 'page', 'stars', 'crumble', 'suck'];   /* no data-transition: every slide still gets its own */
  const KINDS = slides.map((x, i) => KIND[x.dataset.transition] || KIND[AUTO[(i + AUTO.length - 1) % AUTO.length]]);
  const KIND_T = { 1: 1.3, 2: 1.2, 3: 1.2, 4: 1.3, 6: 1.05, 8: 1.05, 9: 1.25, 10: 1.0, 11: 1.0, 12: 1.15, 13: 1.3, 14: 1.3 };   /* seconds */
  /* data-morph="wind|stream|vortex": coming from the slide before, its tiles fly together and become this slide's model or relief */
  const MORPH = {};
  slides.forEach((x, i) => { const path = { wind: 1, stream: 2, vortex: 3 }[x.dataset.morph]; if (i && path) MORPH[i] = { path, land: +x.dataset.morphLand || [0, 1.5, 1.3, 1.6][path] }; });
  const heroOf = i => slides[i].querySelector('.three[data-scene]') || slides[i].querySelector('.relief:not(.full)') || slides[i].querySelector('.relief');
  const KICK = { 2: 0.15, 4: 0.06, 9: 0.1, 10: 0.02, 11: 0.03, 12: 0.1, 13: 0.07, 14: 0.11, 21: 0.08, 22: 0.2, 23: 0.1 };   /* head start in s: something moves with the key press itself */
  const pxCanvas = document.createElement('canvas');
  pxCanvas.className = 'pxfade';
  pxCanvas.setAttribute('aria-hidden', 'true');
  document.body.appendChild(pxCanvas);
  const PX = (() => {
    const gl = still || reduced ? null : pxCanvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false, depth: true, powerPreference: 'high-performance' });
    if (!gl) return null;
    let lost = false;
    pxCanvas.addEventListener('webglcontextlost', () => { lost = true; });   /* then slides change without an effect */
    const HEAD = `#version 300 es
      precision highp float; precision highp int; precision highp sampler2D;
      uniform sampler2D uImg; uniform vec2 uView, uOff, uC, uTo; uniform float uScale, uT, uDir, uAlpha, uLand; uniform int uKind, uPass, uLine;
      out vec4 vCol; out vec3 vMod; flat out vec4 vTile; flat out float vSpan, vUnit; float PX4 = 4.0;   /* edge length of a tile in stage pixels */ uniform float uLod;   /* vMod: tint, brightness, share of the target picture */
      const vec3 BG = ${glv(BG)};
      float h(vec2 p) { p = fract(p * vec2(0.1031, 0.1030)); p += dot(p, p.yx + 33.33); return fract((p.x + p.y) * p.x * 97.31); }
      float vn(vec2 p) { vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f); return mix(mix(h(i), h(i + vec2(1, 0)), f.x), mix(h(i + vec2(0, 1)), h(i + vec2(1, 1)), f.x), f.y); }
      void put(vec2 pos, float s, float extra, vec4 col, float z, vec3 mod_, vec4 tile) {
        vec2 q = (uOff + pos * uScale) / uView * 2.0 - 1.0;
        gl_Position = vec4(q.x, -q.y, z, 1.0); gl_PointSize = max(1.0, PX4 * uScale * s + extra); vUnit = PX4 / 4.0; vCol = col; vMod = mod_; vTile = tile; vSpan = gl_PointSize / max(0.5, PX4 * uScale * s);
      }
      void gone() { gl_Position = vec4(3.0, 3.0, 0.0, 1.0); gl_PointSize = 1.0; vCol = vec4(0.0); vMod = vec3(0.0); vTile = vec4(0.0); vSpan = 1.0; vUnit = 1.0; }
      `;
    const VS = HEAD + `
      void main() {
        int id = uLine == 1 ? gl_VertexID / 2 : gl_VertexID; bool tail = uLine == 1 && (gl_VertexID % 2) == 1;
        ivec2 ci = ivec2(id % 480, id / 480); vec2 c = vec2(ci);
        vec2 uv = (c + 0.5) / vec2(480.0, 270.0), P = uv * vec2(1920.0, 1080.0), pos = P, d = P - uC;
        vec3 col = textureLod(uImg, uv, 2.0).rgb;   /* average of the tile */
        vec3 md = vec3(0.0, 1.0, 0.0);
        float r1 = h(c + 3.1), r2 = h(c + 17.3), r3 = h(c + 51.7), ink = smoothstep(0.03, 0.10, distance(col, BG));

        if (uKind == 14) {   /* turn the page: the sheet rolls off over a cylinder from the lower right corner */
          vec2 p = P; if (uDir < 0.0) p.x = 1920.0 - p.x;
          vec2 n = vec2(0.940, 0.342); float R = 150.0, sm = dot(vec2(1920.0, 1080.0), n), e = clamp(uT / 1.28, 0.0, 1.0);
          e = mix(e, 1.0 - (1.0 - e) * (1.0 - e), 0.55);   /* grips at once, runs out softly */
          float f = mix(sm + 4.0, -3.25 * R, e), s = dot(p, n), z = 0.0; bool back = false;
          if (s > f) {
            float a = (s - f) / R;
            if (a < 3.14159) { p += n * (f + R * sin(a) - s); z = R * (1.0 - cos(a)); md.y = 1.0 - 0.45 * sin(a); }
            else { p += n * (f - (s - f - 3.14159 * R) - s); z = 2.0 * R; a = 3.14159; }
            if (a > 1.5708) { back = true; md = vec3(1.0, 1.0, 0.0); col = mix(${glv(TH.line, 1.15)}, col, 0.16) * (1.18 - 0.38 * sin(a)); }
          }
          if (uDir < 0.0) p.x = 1920.0 - p.x;
          p = vec2(960.0, 540.0) + (p - vec2(960.0, 540.0)) * (1.0 + z / 2300.0);
          if (uPass == 1) { gone(); return; }
          put(p, 1.0 + z / 2300.0, 1.6, vec4(col, uAlpha), 0.5 - z / (4.0 * R), md, vec4(c, 0.0, 0.0)); return;
        }

        float len = length(d), x = uDir > 0.0 ? uv.x : 1.0 - uv.x, dl = 0.0, life = 0.7, s = 1.0, al = 1.0, keep = 0.10, t;
        vec2 n = d / max(len, 1.0);
        #define T(a, b) dl = a; life = b; t = clamp((uT - dl) / life, 0.0, 1.0)
        if (uKind >= 20) { T((uKind == 21 ? 0.30 * x : 0.22 * vn(uv * 8.0)) + 0.12 * r1, 0.6); keep = 0.2; if (ink >= 0.5) s = 1.0 - smoothstep(0.0, 0.25, t); }
        else if (uKind == 1) { T(0.48 * x + 0.14 * r1 + 0.10 * vn(uv * 7.0) - 0.05, 0.62);
          pos += vec2(-uDir * (520.0 + 1200.0 * r2) * t * t * 1.3, (sin(uv.y * 11.0 + t * 5.0 + r3 * 4.0) * 80.0 - 170.0 * r1) * t); s = 1.0 - pow(t, 1.6); }
        else if (uKind == 2) { T(0.34 * (1.0 - uv.y) + 0.20 * r1 + 0.1 * vn(uv * vec2(14.0, 5.0)) - 0.04, 0.70);
          pos += vec2((r3 - 0.5) * 220.0 * t, 1500.0 * t * (0.3 + 0.7 * t) * (0.6 + 0.8 * r2)); s = 1.0 - 0.35 * t; }
        else if (uKind == 3) { T(0.12 * r1 + 0.20 * (1.0 - len / 1100.0), 0.88);
          float a = uDir * t * t * (5.0 + 2.2 * r2), q = len * (1.0 - t * t); pos = uC + mat2(cos(a), sin(a), -sin(a), cos(a)) * n * q; s = 1.0 - 0.8 * t; }
        else if (uKind == 4) { T(0.28 * min(len / 1100.0, 1.0) + 0.08 * r1, 0.95);
          pos += normalize(d + (vec2(r2, r3) - 0.5) * 120.0) * (180.0 + 1050.0 * r2) * (1.0 - pow(1.0 - t, 1.7)); pos.y += 520.0 * t * t; s = 1.0 - t; }
        else if (uKind == 6) { float k = floor(c.x / 12.0); T(0.28 * h(vec2(k, 3.0)), 0.70); pos.y += (mod(k, 2.0) < 0.5 ? 1.0 : -1.0) * 1300.0 * pow(t, 1.75); keep = 0.05; }
        else if (uKind == 8) { float k = floor(c.y / 8.0); T(0.32 * h(vec2(k, 9.0)), 0.66);   /* whole rows, no noise */
          pos.x += (mod(k, 2.0) < 0.5 ? 1.0 : -1.0) * uDir * 2200.0 * pow(t, 2.1); keep = 0.05; }
        else if (uKind == 9) { T(0.38 * distance(P, uTo) / 1500.0 + 0.12 * r1, 0.76); float e = t * t * (3.0 - 2.0 * t);
          pos = mix(P, uTo + (vec2(r2, r3) - 0.5) * 320.0, e); pos.y -= sin(3.14159 * e) * 190.0 * (r3 + 0.15); s = 1.0 - 0.5 * e; al = 1.0 - smoothstep(0.75, 1.0, t); }
        else if (uKind == 10) { T(0.12 * r1 + 0.10 * vn(uv * 9.0) - 0.02, 0.72); pos = uC + d * (1.0 + 2.6 * t * t * (0.5 + r2)); s = 1.0 + 3.0 * t * t; al = 1.0 - t * t; }
        else if (uKind == 11) { T(0.62 * (x * 0.6 + uv.y * 0.4) + 0.03 * r1, 0.34); pos += vec2(-uDir * 70.0, -100.0) * t; s = 1.0 - t; }
        else if (uKind == 13) {   /* star flight: a short breath, then the tiles draw light streaks and rush past the viewer */
          T(0.22 * len / 1100.0 + 0.10 * r1, 0.95);
          vec2 dd = d + (vec2(r2, r3) - 0.5) * 90.0 * smoothstep(0.0, 0.3, t);
          float q = tail ? max(0.0, t - 0.05 - 0.16 * t * (0.6 + r2)) : t;
          pos = uC + dd * (exp(3.6 * q * q * (0.5 + 0.9 * r2)) - 0.07 * sin(3.14159 * min(1.0, q * 3.2)));
          col = mix(col, mix(vec3(1.0), ${glv(TH.accentL)}, 0.35), 0.65 * smoothstep(0.1, 0.6, t)); md.x = uLine == 1 ? 1.0 : smoothstep(0.05, 0.4, t); s = uLine == 1 ? 1.0 : 1.0 - 0.55 * smoothstep(0.1, 0.5, t);
          al = (1.0 - smoothstep(0.7, 1.0, t)) * (tail ? 0.0 : 1.0); if (uLine == 1 && (t < 0.06 || ink < 0.5)) { gone(); return; } }
        else { vec2 q = vec2(960.0, 1150.0); T(0.24 * distance(P, q) / 1500.0 + 0.08 * r1 - 0.02, 0.76); float e = t * (0.35 + 0.65 * t); pos = mix(P, q, e); pos.x += sin(e * 6.0 + uv.y * 4.0) * 140.0 * (1.0 - e) * e * 4.0; s = 1.0 - 0.6 * e; }
        bool moving = t > 0.0;
        if (ink < 0.5) { s *= 1.0 - smoothstep(0.0, keep, t); pos = P; }   /* background only clears the view */
        if (moving != (uPass == 1) || s < 0.03 || (al < 0.01 && uLine == 0) || t >= 1.0) { gone(); return; }
        put(pos, s, moving ? 0.0 : 1.0, vec4(col, al * uAlpha), 0.0, md, vec4(c, 0.0, 0.0));
      }`;
    /* morph: every point knows start tile, target tile and target colour. Without a target (65535) it flies away. */
    const VM = HEAD + `
      layout(location = 0) in vec2 aS; layout(location = 1) in vec2 aD; layout(location = 2) in vec3 aC;
      void main() {
        PX4 = 2.0; vec2 sub = vec2(float(gl_VertexID & 1), float(gl_VertexID >> 1)) * 0.5;   /* every tile splits into four quarters that fly separately */
        vec2 uv = (aS + sub + 0.25) / vec2(480.0, 270.0), P = uv * vec2(1920.0, 1080.0), Q = (aD + sub + 0.25) * 4.0, pos;
        vec3 col = textureLod(uImg, uv, 2.0).rgb;
        float id = float(gl_InstanceID % 4096) + float(gl_VertexID) * 0.37, r1 = h(aS + id * 0.137), r2 = h(aS.yx + 17.3 + id * 0.071), r3 = h(aS + 51.7 + float(gl_VertexID) * 0.21), s = 1.0, al = 1.0, dl, life, t, e;
        bool none = aD.x > 480.0; float x = uv.x;
        if (uKind == 21) {          /* wind carries the old slide to the left, the new relief settles out of it */
          dl = 0.34 * x + 0.14 * r1; life = uLand - 0.48; t = clamp((uT - dl) / life, 0.0, 1.0);
          if (none) { pos = P + vec2(-(620.0 + 1300.0 * r2) * t * t * 1.3, (sin(uv.y * 11.0 + t * 5.0 + r3 * 4.0) * 90.0 - 190.0 * r1) * t); s = 1.0 - pow(t, 1.4); }
          else { e = t * t * t * (t * (t * 6.0 - 15.0) + 10.0); pos = mix(P, Q, e); float b = sin(3.14159 * e);
            pos += vec2(-b * (60.0 + 260.0 * r2), b * (sin(uv.y * 9.0 + e * 5.0 + r3 * 3.0) * 130.0 - 60.0)); }
        } else if (uKind == 22) {   /* stream in an arc over to the model */
          dl = 0.30 * distance(P, uTo) / 1700.0 + 0.10 * r1; life = uLand - 0.42; t = clamp((uT - dl) / life, 0.0, 1.0); e = t * t * t * (t * (t * 6.0 - 15.0) + 10.0);
          vec2 q = none ? uTo + (vec2(r2, r3) - 0.5) * vec2(420.0, 130.0) : Q;
          pos = mix(P, q, e); pos.y -= sin(3.14159 * e) * (60.0 + 210.0 * r3); if (none) al = 1.0 - smoothstep(0.6, 0.95, t);
        } else {                    /* vortex: everything circles the model's place and then settles onto it */
          vec2 a = P - uTo, b = (none ? uTo + (vec2(r2, r3) - 0.5) * 360.0 : Q) - uTo; float ra = length(a), rb = length(b);
          dl = 0.16 * r1 + 0.14 * (ra / 1700.0); life = uLand - 0.32; t = clamp((uT - dl) / life, 0.0, 1.0); e = t * t * (3.0 - 2.0 * t);
          float aa = atan(a.y, a.x), ab = atan(b.y, b.x), da = mod(ab - aa + 3.14159, 6.28318) - 3.14159, er = smoothstep(0.0, 0.8, t);
          float ang = aa + (da + 6.28318 * (r2 < 0.5 ? 1.0 : 2.0)) * e, rad = mix(ra, rb, er) + sin(3.14159 * t) * (50.0 + 120.0 * r3);
          pos = uTo + vec2(cos(ang), sin(ang) * mix(1.0, 1.0 - 0.25 * sin(3.14159 * t), 1.0)) * rad; pos = mix(pos, uTo + b, smoothstep(0.82, 1.0, t));
          if (none) al = 1.0 - smoothstep(0.55, 0.9, t);
        }
        float k = none ? 0.0 : smoothstep(0.35, 0.80, t);
        if (s < 0.03 || al < 0.01 || (none && t >= 1.0)) { gone(); return; }
        put(pos, s * (1.0 - 0.25 * sin(3.14159 * t)), t <= 0.0 || t >= 1.0 ? 1.0 : 0.0, vec4(col, al * uAlpha), 0.0, vec3(0.0, 1.0, k), vec4(aS + sub, aD + sub));
      }`;
    const FS = `#version 300 es
      precision highp float; precision highp int; precision highp sampler2D;
      in vec4 vCol; in vec3 vMod; flat in vec4 vTile; out vec4 o;
      uniform sampler2D uImg, uDst; uniform float uLod, uScale; uniform int uLine;
      flat in float vSpan, vUnit;
      void main() {
        if (vCol.a < 0.004) discard;
        vec3 c = vCol.rgb;
        if (uLine == 0 && vMod.x < 0.999) {
          vec2 q = (0.5 + (gl_PointCoord - 0.5) * vSpan) * vUnit;   /* position inside the tile, even if points overlap a little */
          c = textureLod(uImg, (vTile.xy + q) / vec2(480.0, 270.0), uLod).rgb;
          if (vMod.z > 0.0) c = mix(c, textureLod(uDst, (vTile.zw + q) / vec2(480.0, 270.0), uLod).rgb, vMod.z);
          c = mix(c, vCol.rgb, vMod.x);
        }
        c *= vMod.y;
        o = vec4(c * vCol.a, vCol.a);
      }`;
    const sh = (t, s) => { const x = gl.createShader(t); gl.shaderSource(x, s); gl.compileShader(x); if (!gl.getShaderParameter(x, gl.COMPILE_STATUS)) console.error(gl.getShaderInfoLog(x)); return x; };
    const NAMES = ['uImg', 'uView', 'uOff', 'uC', 'uTo', 'uScale', 'uT', 'uDir', 'uAlpha', 'uLand', 'uKind', 'uPass', 'uLine', 'uLod', 'uDst'];
    const make = vs => {
      const pr = gl.createProgram();
      gl.attachShader(pr, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FS)); gl.linkProgram(pr);
      if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) { console.error(gl.getProgramInfoLog(pr)); return null; }
      const U = {}; NAMES.forEach(k => { U[k] = gl.getUniformLocation(pr, k); });
      return { pr, U };
    };
    const grid = make(VS), flow = make(VM);
    if (!grid || !flow) return null;
    const vaoGrid = gl.createVertexArray();
    const layout = () => {
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.UNSIGNED_SHORT, false, 12, 0);
    gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 2, gl.UNSIGNED_SHORT, false, 12, 4);
    gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2, 3, gl.UNSIGNED_BYTE, true, 12, 8);
    [0, 1, 2].forEach(k => gl.vertexAttribDivisor(k, 1));
    };
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    /* Slide pictures in full size (text layer only). The current one lies decoded and ready; the running 3D scene and relief are stamped in at take-off. */
    const big = document.createElement('canvas'); big.width = 1920; big.height = 1080;
    const gb = big.getContext('2d', { alpha: false });
    const cv = document.createElement('canvas'); cv.width = 480; cv.height = 270;
    const g2 = cv.getContext('2d', { willReadFrequently: true });
    const texture = () => {
      const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
      [[gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]].forEach(([k, v]) => gl.texParameteri(gl.TEXTURE_2D, k, v));
      gl.texStorage2D(gl.TEXTURE_2D, 4, gl.RGBA8, 1920, 1080);
      return t;
    };
    const load = (t, src) => { gl.bindTexture(gl.TEXTURE_2D, t); gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, gl.RGBA, gl.UNSIGNED_BYTE, src); gl.generateMipmap(gl.TEXTURE_2D); };
    const srcTex = texture();
    const pics = slides.map((s, i) => { const im = new Image(); im.src = ASSETS['slide' + (i + 1)] || ''; return im; });
    const snaps = {}; Object.keys(MORPH).forEach(k => { const im = new Image(); im.src = ASSETS['still' + k] || ''; snaps[k] = im; });   /* still of the model on the starting slide */
    let bmp = null, bmpOf = -1;
    const small = src => { g2.imageSmoothingQuality = 'high'; g2.drawImage(src, 0, 0, 480, 270); return g2.getImageData(0, 0, 480, 270); };
    /* tiles with content: [x, y, r, g, b] in a row. rect (in tiles) limits the area */
    const cells = (img, rect, min) => {
      const out = [], px = img.data, [x0, y0, x1, y1] = rect || [0, 0, 480, 270];
      for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) {
        const k = (y * 480 + x) * 4, a = px[k + 3] / 255, r = px[k] * a + BGB[0] * (1 - a), g = px[k + 1] * a + BGB[1] * (1 - a), b = px[k + 2] * a + BGB[2] * (1 - a);
        if (Math.hypot(r - BGB[0], g - BGB[1], b - BGB[2]) > min) out.push(x, y, r, g, b);
      }
      return out;
    };
    /* The picture shows the final state. Parts that have not appeared yet (data-at) and open checkboxes are taken back in it, otherwise they pop up at take-off */
    let layer = null;
    const pending = (i, pic) => {
      const late = slides[i].querySelectorAll('[data-at]:not(.on)'), open = slides[i].querySelectorAll('input[data-check-at]:not(:checked)');
      if (!late.length && !open.length) return pic;
      if (!layer) { layer = document.createElement('canvas'); layer.width = 1920; layer.height = 1080; }
      const g = layer.getContext('2d'), st = stage.getBoundingClientRect(), k = 1920 / st.width;
      const box = (el, pad) => { const b = el.getBoundingClientRect(); return [(b.left - st.left) * k - pad, (b.top - st.top) * k - pad, b.width * k + 2 * pad, b.height * k + 2 * pad]; };
      g.globalAlpha = 1; g.globalCompositeOperation = 'source-over'; g.clearRect(0, 0, 1920, 1080); g.drawImage(pic, 0, 0, 1920, 1080);
      g.globalCompositeOperation = 'destination-out';
      late.forEach(el => { g.globalAlpha = 1 - getComputedStyle(el).opacity; g.fillRect(...box(el, 4)); });
      open.forEach(inp => {
        const mark = inp.parentElement.querySelector('.mark'), svg = mark && mark.querySelector('svg');
        if (!svg) return;
        const o = +getComputedStyle(mark).opacity, [x, y, w, h] = box(svg, 0);
        g.globalAlpha = 1; g.fillRect(x - 4, y - 4, w + 8, h + 8);
        g.globalAlpha = 1 - o; g.fillRect(...box(mark, 0));
        g.globalCompositeOperation = 'source-over'; g.globalAlpha = o; g.strokeStyle = getComputedStyle(svg).color; g.lineWidth = w / 12;   /* empty box */
        g.beginPath(); g.roundRect(x + w / 24, y + h / 24, w * 22 / 24, h * 22 / 24, w / 8); g.stroke();
        g.globalCompositeOperation = 'destination-out';
      });
      return layer;
    };
    let cur = null;
    const sorted = (list, key) => { const n = list.length / 5, idx = Array.from({ length: n }, (_, i) => i), v = new Float32Array(n); for (let i = 0; i < n; i++) v[i] = key(list[i * 5], list[i * 5 + 1]); return idx.sort((p, q) => v[p] - v[q]); };
    return {
      ready: i => !lost && !!pics[i] && pics[i].complete && pics[i].naturalWidth > 0,
      loaded: () => Promise.all(pics.concat(Object.values(snaps)).filter(im => im.getAttribute('src')).map(im => im.decode().catch(() => {}))),
      prepare(i) { if (bmpOf === i || !pics[i] || !pics[i].naturalWidth) return; bmpOf = i; if (bmp) { bmp.close(); bmp = null; } createImageBitmap(pics[i]).then(b => { if (bmpOf === i) bmp = b; else b.close(); }).catch(() => {}); },
      cells, small,
      /* relief of a slide on its own, as the target of a morph */
      relief(i) {
        const list = reliefPool.get(i) || (reliefs.get(i) || {}).list;
        if (!list || !list.length) return null;
        const c = document.createElement('canvas'); c.width = 1920; c.height = 1080;
        const g = c.getContext('2d', { alpha: false }); g.fillStyle = BG; g.fillRect(0, 0, 1920, 1080);
        list.forEach(h => h.stamp(g, true));
        return c;
      },
      begin(i, o) {
        gb.fillStyle = BG; gb.fillRect(0, 0, 1920, 1080);
        slides[i].querySelectorAll('.relief.sharp .relief-photo').forEach(im => { const el = im.parentElement, k = Math.max(el.offsetWidth / im.naturalWidth, el.offsetHeight / im.naturalHeight), w = el.offsetWidth / k, h = el.offsetHeight / k; gb.drawImage(im, (im.naturalWidth - w) / 2, (im.naturalHeight - h) / 2, w, h, el.offsetLeft, el.offsetTop, el.offsetWidth, el.offsetHeight); });
        ((reliefs.get(i) || {}).list || []).forEach(h => h.stamp(gb));
        (pool3D.get(i) || []).forEach(h => h.stamp(gb));
        gb.drawImage(pending(i, bmpOf === i && bmp ? bmp : pics[i]), 0, 0, 1920, 1080);   /* text layer with transparent background */
        /* texts that change while the slide runs (counters, status): draw them as they stand right now */
        const st = stage.getBoundingClientRect(), k = 1920 / st.width;
        slides[i].querySelectorAll('[data-live]').forEach(el => {
          const c = getComputedStyle(el), b = el.getBoundingClientRect(), t = el.textContent;
          if (!t || !b.width) return;
          gb.font = `${c.fontWeight} ${c.fontSize} ${c.fontFamily}`; gb.fillStyle = c.color; gb.globalAlpha = +c.opacity; gb.textAlign = 'left'; gb.textBaseline = 'alphabetic';
          const m = gb.measureText(t), asc = m.fontBoundingBoxAscent, desc = m.fontBoundingBoxDescent, h = b.height * k;
          gb.fillText(t, (b.left - st.left) * k, (b.top - st.top) * k + (h - asc - desc) / 2 + asc);
          gb.globalAlpha = 1;
        });
        const dpr = Math.min(2, devicePixelRatio || 1), w = Math.round(innerWidth * dpr), h = Math.round(innerHeight * dpr), r = stage.getBoundingClientRect();
        if (pxCanvas.width !== w || pxCanvas.height !== h) { pxCanvas.width = w; pxCanvas.height = h; }
        gl.viewport(0, 0, w, h);
        if (o.target) { gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, o.target.tex); }
        gl.activeTexture(gl.TEXTURE0); load(srcTex, big);
        const lod = Math.max(0, Math.log2(1920 / (r.width * dpr)));
        [grid, flow].forEach(({ pr, U }) => {
          gl.useProgram(pr);
          gl.uniform2f(U.uView, w, h); gl.uniform2f(U.uOff, r.left * dpr, r.top * dpr); gl.uniform1f(U.uScale, r.width / 1920 * dpr);
          gl.uniform2f(U.uC, o.c[0], o.c[1]); gl.uniform2f(U.uTo, o.to[0], o.to[1]); gl.uniform1f(U.uDir, o.dir); gl.uniform1i(U.uKind, o.kind); gl.uniform1f(U.uLand, o.land || 1); gl.uniform1f(U.uLod, lod); gl.uniform1i(U.uImg, 0); gl.uniform1i(U.uDst, 1);
        });
        cur = o;
      },
      /* o: { i target slide, kind, to, target } */
      pair(o) {
        const el = slides[o.i - 1].querySelector('.three');
        gb.fillStyle = BG; gb.fillRect(0, 0, 1920, 1080);
        (reliefPool.get(o.i - 1) || (reliefs.get(o.i - 1) || {}).list || []).forEach(h => h.stamp(gb, true));
        gb.drawImage(pics[o.i - 1], 0, 0, 1920, 1080);
        g2.imageSmoothingQuality = 'high'; g2.drawImage(big, 0, 0, 480, 270);
        if (el && snaps[o.i] && snaps[o.i].naturalWidth) g2.drawImage(snaps[o.i], el.offsetLeft / 4, el.offsetTop / 4, el.offsetWidth / 4, el.offsetHeight / 4);
        const S = cells(g2.getImageData(0, 0, 480, 270), null, 22);
        /* build pairs: sorted by the same order, neighbours fly together, which gives ribbons instead of noise */
        const D = o.target.list, ns = S.length / 5, nd = D.length / 5;
        const key = o.kind === 23 ? (x, y) => Math.atan2(y * 4 - o.to[1], x * 4 - o.to[0]) + Math.random() * 0.5 : (x, y) => x * 4 + y * 0.6 + Math.random() * 160;
        const si = sorted(S, key), di = sorted(D, key), hit = Math.max(nd, Math.min(ns, nd * 3)), n = Math.max(ns, hit);
        const data = new ArrayBuffer(n * 12), u = new Uint16Array(data), b = new Uint8Array(data);
        const free = ns > hit ? ns / hit : 0;   /* let surplus tiles fly away, evenly distributed */
        let m = 0;
        for (let k = 0; k < n; k++) {
          const a = si[ns >= n ? k : Math.floor(k * ns / n)] * 5, lands = !free || Math.floor(k / free) !== Math.floor((k - 1) / free) || k === 0;
          u[k * 6] = S[a]; u[k * 6 + 1] = S[a + 1];
          if (!lands) { u[k * 6 + 2] = 65535; continue; }
          const q = di[Math.min(nd - 1, Math.floor(m * nd / hit))] * 5; m++;
          u[k * 6 + 2] = D[q]; u[k * 6 + 3] = D[q + 1]; b[k * 12 + 8] = D[q + 2]; b[k * 12 + 9] = D[q + 3]; b[k * 12 + 10] = D[q + 4];
        }
        const f = o.target;
        f.vao = gl.createVertexArray(); gl.bindVertexArray(f.vao);
        gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); layout(); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
        f.count = n;
        gl.activeTexture(gl.TEXTURE1); f.tex = texture(); load(f.tex, o.target.img); gl.activeTexture(gl.TEXTURE0);
      },
      /* play once unseen, so the first transition has nothing left to compile */
      prime(i, target) { [1, 13, 14].forEach(kind => { this.begin(i, { kind, dir: 1, to: [0, 0], c: [960, 540], target: kind === 1 ? target : null, land: 1.3 }); this.draw(0.2, 0); }); this.wipe(); },
      draw(t, alpha) {
        gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        const page = cur.kind === 14, { pr, U } = grid;
        if (page) gl.enable(gl.DEPTH_TEST); else gl.disable(gl.DEPTH_TEST);
        gl.depthFunc(gl.LEQUAL);
        gl.useProgram(pr); gl.bindVertexArray(vaoGrid);
        gl.uniform1f(U.uT, t); gl.uniform1f(U.uAlpha, alpha); gl.uniform1i(U.uLine, 0);
        for (let k = 0; k < (page ? 1 : 2); k++) { gl.uniform1i(U.uPass, k); gl.drawArrays(gl.POINTS, 0, 480 * 270); }   /* resting tiles first, then flying ones */
        if (cur.kind === 13) { gl.uniform1i(U.uLine, 1); gl.drawArrays(gl.LINES, 0, 480 * 270 * 2); }
        if (cur.target) {
          gl.useProgram(flow.pr); gl.bindVertexArray(cur.target.vao);
          gl.uniform1f(flow.U.uT, t); gl.uniform1f(flow.U.uAlpha, alpha);
          gl.drawArraysInstanced(gl.POINTS, 0, 4, cur.target.count);
        }
      },
      wipe() { gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); },
    };
  })();
  /* target tiles of a morph: from the relief, or straight from the prepared 3D scene */
  const targets = new Map();
  function morphTarget(i, build) {
    if (!PX || !MORPH[i]) return null;
    if (!targets.has(i)) {
      if (!build || !PX.ready(i) || !PX.ready(i - 1)) return null;   /* only computed in quiet moments */
      const inst = pool3D.get(i), img = heroOf(i) && heroOf(i).classList.contains('relief') ? PX.relief(i) : inst && inst[0] && inst[0].portrait();
      if (!img) return null;
      const list = PX.cells(PX.small(img), null, 20);
      if (list.length < 500) return null;
      let sx = 0, sy = 0; const n = list.length / 5;
      for (let q = 0; q < list.length; q += 5) { sx += list[q]; sy += list[q + 1]; }
      const goal = { list, img, to: [sx / n * 4, sy / n * 4] };
      PX.pair({ i, kind: 20 + MORPH[i].path, to: goal.to, target: goal });
      targets.set(i, goal);
    }
    return targets.get(i);
  }
  let slidesReady = false;   /* from here on the slide strip exists */
  let trans = null, navTarget = -1, lastClick = null, loading = false, startAt = 0;
  addEventListener('pointerdown', e => { lastClick = { x: e.clientX, y: e.clientY, at: performance.now() }; }, true);
  function endTrans() { if (!trans) return; cancelAnimationFrame(trans.raf); if (!trans.swapped) trans.swap(); trans.land(); PX.wipe(); trans = null; }
  function go(i) {
    i = Math.max(0, Math.min(N - 1, i | 0));
    if (loading) { startAt = i; return; }
    if (trans && trans.swapped) {   /* pressed on in mid-transition: restart nothing, no hard cut */
      navTarget = i;
      trans.land();
      if (trans.morph && !trans.fade) trans.fade = performance.now();
      if (i !== index) show(i, { late: 40 });
      return;
    }
    endTrans();
    navTarget = i;
    if (i === index) return;
    if (index < 0 || !PX || !PX.ready(index)) { show(i); return; }
    const dir = i > index ? 1 : -1, r = stage.getBoundingClientRect(), k = 1920 / r.width;
    const el = heroOf(i), fresh = lastClick && performance.now() - lastClick.at < 400;
    const target = dir > 0 && i === index + 1 ? morphTarget(i) : null, M = target && MORPH[i];
    const kind = M ? 20 + M.path : KINDS[dir > 0 ? i : index] || 1;
    let to = el ? [el.offsetLeft + el.offsetWidth / 2, el.offsetTop + el.offsetHeight / 2] : [1500, 300];
    if (target) to = target.to;
    PX.begin(index, { kind, dir, to, target, land: M ? M.land : 0, c: fresh && kind === 4 || fresh && kind === 10 ? [(lastClick.x - r.left) * k, (lastClick.y - r.top) * k] : [960, 540] });
    const hidden = M ? el : null, END = M ? M.land + 0.24 : KIND_T[kind], kick = KICK[kind] || 0.08;
    const t = trans = {
      raf: 0, swapped: false, landed: !M, morph: !!M, fade: 0,
      swap() { t.swapped = true; if (hidden) hidden.style.opacity = '0'; show(i, M ? { built: true, land: (M.land - kick) * 1000, late: 300 } : { late: kind === 14 ? 420 : 280 }); },
      land() { if (t.landed) return; t.landed = true; if (hidden) hidden.style.opacity = ''; },
    };
    let run = null;
    const frame = now => {
      if (!t.swapped) { PX.draw(0, 1); t.swap(); }          /* the slide becomes the tile picture, and underneath it the slide changes in the same frame */
      else {
        if (run === null) run = now - 16;
        const s = (now - run) / 1000 + kick;
        if (M && s >= M.land) t.land();
        const out = t.fade ? Math.max(0, 1 - (now - t.fade) / 260) : 1;
        PX.draw(s, Math.min(out, M && s > M.land ? Math.max(0, 1 - (s - M.land) / 0.24) : 1));   /* landed: the pixel picture fades into the real model */
        if (s >= END || out <= 0) { t.land(); trans = null; PX.wipe(); return; }
      }
      t.raf = requestAnimationFrame(frame);
    };
    t.raf = requestAnimationFrame(frame);
  }
  /* key R: play the effects of the current slide again from the start */
  function replay() {
    if (trans || loading || index < 0) return;
    const i = index, s = slides[i];
    document.body.classList.add('no-trans');          /* otherwise texts would fade back from where they are */
    s.classList.remove('active');
    unmountReliefs(i); unmount3D(i); fxLeave(i);
    if (shared3D) shared3D.renderer.clear();
    if (cloudOne) cloudOne.stop();
    void s.offsetWidth;                               /* restarts the CSS animations */
    document.body.classList.remove('no-trans');
    index = -1;
    show(i);
  }
  const next = () => go((trans ? navTarget : index) + 1);
  const prev = () => go((trans ? navTarget : index) - 1);

  /* ---------- Notes (key N) ---------- */
  function renderNotes() {
    const s = slides[index];
    const notes = s.querySelector('.notes');
    notesPanel.innerHTML = `<h4>${index + 1} / ${N} · ${esc(s.dataset.label)}${s.dataset.time ? ' · ' + say('about') + ' ' + esc(s.dataset.time) + ' min' : ''}</h4>` + (notes ? notes.innerHTML : '');
    notesPanel.scrollTop = 0;
  }
  function toggleNotes() {
    document.body.classList.toggle('notes-open');
    if (document.body.classList.contains('notes-open')) renderNotes();
    fit();
  }

  /* ---------- Help, hint, black screen, fullscreen ---------- */
  let toastTimer = null;
  function toast(html, ms) {
    toastEl.innerHTML = html;
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('show'), ms || 4000);
  }
  const toggleHelp = force => help.classList.toggle('open', force);
  const toggleBlack = force => blackout.classList.toggle('on', force);
  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(() => {});
  }

  /* ---------- Presenter view (key P) ---------- */
  let presenterWin = null;
  function openPresenter() {
    if (presenterWin && !presenterWin.closed) { presenterWin.focus(); return; }
    const base = location.href.split('#')[0].split('?')[0];
    presenterWin = window.open(base + '?view=presenter#' + (index + 1), 'presenter', 'popup,width=1280,height=820');
    if (!presenterWin) toast(say('popupBlocked'), 7000);
    else toast(say('presenterOpen'), 6000);
  }
  function sendToPresenter(msg) {
    if (presenterWin && !presenterWin.closed) {
      try { presenterWin.postMessage(Object.assign({ app: 'deck' }, msg), '*'); } catch (e) {}
    }
  }
  addEventListener('message', e => {
    const d = e.data || {};
    if (d.app !== 'deck') return;
    if (e.source && e.source !== window) presenterWin = e.source;
    if (d.type === 'hello') sendToPresenter({ type: 'slide', index });
    if (d.type === 'go') go(d.index);
    if (d.type === 'black') toggleBlack(!!d.on);
    if (d.type === 'replay') replay();
  });

  /* ---------- Index cards (key K) ---------- */
  function buildCards() {
    const wrap = document.getElementById('cards');
    wrap.innerHTML = '';
    for (let i = 0; i < N; i += 4) {
      const sheet = document.createElement('div');
      sheet.className = 'card-sheet';
      for (let j = i; j < Math.min(i + 4, N); j++) {
        const s = slides[j];
        const pts = s.querySelector('.card-points');
        const card = document.createElement('article');
        card.className = 'card';
        card.innerHTML = `<header><b>${j + 1} / ${N}</b><span>${esc(s.dataset.label)}</span>${s.dataset.time ? `<em>${say('about')} ${esc(s.dataset.time)}</em>` : ''}</header>`
          + (pts ? `<ul>${pts.innerHTML}</ul>` : '')
          + (j < N - 1 ? `<footer>${say('then')}: ${esc(slides[j + 1].dataset.label)}</footer>` : `<footer>${say('end')}</footer>`);
        sheet.appendChild(card);
      }
      wrap.appendChild(sheet);
    }
  }
  function printCards() {
    buildCards();
    document.body.classList.add('print-cards');
    setTimeout(() => window.print(), 60);
  }
  addEventListener('afterprint', () => document.body.classList.remove('print-cards'));
  addEventListener('beforeprint', () => fxLeave(index));   /* end running effects so that the final state is printed */

  /* ---------- Keyboard ---------- */
  let digits = '', digitTimer = null;
  addEventListener('keydown', e => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key;
    if (help.classList.contains('open') && (k === 'Escape' || k === '?' || k === 'h' || k === 'H')) { toggleHelp(false); e.preventDefault(); return; }
    if (/^[0-9]$/.test(k)) {
      digits += k;
      clearTimeout(digitTimer);
      digitTimer = setTimeout(() => { digits = ''; }, 1600);
      toast(say('jump', { n: digits }), 1600);
      return;
    }
    switch (k) {
      case 'Enter':
        if (digits) { go(parseInt(digits, 10) - 1); digits = ''; toastEl.classList.remove('show'); }
        else next();
        break;
      case 'ArrowRight': case 'ArrowDown': case 'PageDown': next(); break;
      case ' ': if (e.shiftKey) prev(); else next(); break;
      case 'ArrowLeft': case 'ArrowUp': case 'PageUp': case 'Backspace': prev(); break;
      case 'Home': go(0); break;
      case 'End': go(N - 1); break;
      case 'f': case 'F': toggleFullscreen(); break;
      case 'n': case 'N': toggleNotes(); break;
      case 'p': case 'P': openPresenter(); break;
      case 'r': case 'R': replay(); break;
      case 'k': case 'K': printCards(); break;
      case 'b': case 'B': case '.': toggleBlack(); break;
      case '?': case 'h': case 'H': toggleHelp(); break;
      case 'Escape': toggleHelp(false); toggleBlack(false); strip.close(0); break;
      default: return;
    }
    e.preventDefault();
  });

  /* ---------- Mouse and touch ---------- */
  document.addEventListener('click', e => {
    const t = e.target;
    const act = t.closest('[data-act]');
    if (act) { ({ prev, next, help: () => toggleHelp(), fs: toggleFullscreen })[act.dataset.act](); return; }
    const jump = t.closest('[data-go]');
    if (jump) { go(parseInt(jump.dataset.go, 10) - 1); return; }
    if (help.classList.contains('open')) { toggleHelp(false); return; }
    if (blackout.classList.contains('on')) { toggleBlack(false); return; }
    if (t.closest('.relief, .notes-panel, .no-nav, label, a, button, .toast, .strip, .folio')) return;
    if (t.closest('.viewport')) next();
  });
  /* ---------- Slide strip: hover or tap the slide number, click a picture, drag the line to scroll ---------- */
  const strip = (() => {
    let el = null, row = null, bar = null, knob = null, timer = 0, drag = null;
    const build = () => {
      el = document.createElement('div');
      el.className = 'strip';
      el.setAttribute('role', 'navigation');
      el.setAttribute('aria-label', say('allSlides'));
      el.innerHTML = '<div class="strip-row"></div><div class="strip-bar"><i></i></div>';
      [row, bar] = el.children; knob = bar.firstChild;
      slides.forEach((s, k) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.innerHTML = `<span class="pic"></span><span class="cap"><b>${k + 1}</b><span>${esc(s.dataset.label)}</span></span>`;
        const im = new Image(); im.src = ASSETS['thumb' + (k + 1)] || ''; im.alt = ''; im.decoding = 'async';
        b.firstChild.appendChild(im);
        b.addEventListener('click', () => go(k));
        row.appendChild(b);
      });
      document.body.appendChild(el);
      const size = () => {   /* handle as wide as the visible share */
        const part = Math.min(1, row.clientWidth / row.scrollWidth), way = row.scrollWidth - row.clientWidth;
        knob.style.width = part * 100 + '%';
        knob.style.left = (way > 0 ? row.scrollLeft / way : 0) * (1 - part) * 100 + '%';
        bar.style.visibility = part < 1 ? '' : 'hidden';
      };
      row.addEventListener('scroll', size, { passive: true });
      addEventListener('resize', size);
      el.addEventListener('wheel', e => {   /* wheel and touchpad scroll the strip here, not the slides */
        e.preventDefault(); e.stopPropagation();
        row.scrollLeft += (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY) * (e.deltaMode === 1 ? 30 : 1);
      }, { passive: false });
      const to = x => { const r = bar.getBoundingClientRect(), w = knob.offsetWidth; row.scrollLeft = (x - r.left - drag) / Math.max(1, r.width - w) * (row.scrollWidth - row.clientWidth); };
      bar.addEventListener('pointerdown', e => {
        const k = knob.getBoundingClientRect();
        drag = e.clientX >= k.left && e.clientX <= k.right ? e.clientX - k.left : k.width / 2;
        bar.setPointerCapture(e.pointerId); to(e.clientX);
      });
      bar.addEventListener('pointermove', e => { if (drag !== null) to(e.clientX); });
      ['pointerup', 'pointercancel'].forEach(n => bar.addEventListener(n, () => { drag = null; }));
      el.addEventListener('pointerenter', () => clearTimeout(timer));
      el.addEventListener('pointerleave', () => { if (drag === null) api.close(260); });
      el.size = size;
    };
    const api = {
      open() {
        clearTimeout(timer);
        if (!el) { build(); void el.offsetWidth; }
        if (el.classList.contains('open')) return;
        api.mark(false);
        el.classList.add('open');
      },
      close(ms) { if (!el) return; clearTimeout(timer); timer = setTimeout(() => el.classList.remove('open'), ms); },
      isOpen: () => !!el && el.classList.contains('open'),
      mark(smooth) {   /* highlight the current slide and centre it */
        if (!el) return;
        [...row.children].forEach((b, k) => b.classList.toggle('now', k === index));
        const b = row.children[index];
        if (b) row.scrollTo({ left: b.offsetLeft + b.offsetWidth / 2 - row.clientWidth / 2, behavior: smooth ? 'smooth' : 'auto' });
        el.size();
      },
    };
    slides.forEach(s => {
      const f = s.querySelector('.folio');
      if (!f) return;
      f.addEventListener('pointerenter', e => { if (e.pointerType !== 'touch') api.open(); });
      f.addEventListener('pointerleave', e => { if (e.pointerType !== 'touch') api.close(320); });
      f.addEventListener('click', () => (api.isOpen() ? api.close(0) : api.open()));
    });
    return api;
  })();
  slidesReady = true;
  let uiTimer = null;
  addEventListener('pointermove', () => {
    document.body.classList.add('ui-visible');
    clearTimeout(uiTimer);
    uiTimer = setTimeout(() => { if (!strip.isOpen()) document.body.classList.remove('ui-visible'); }, 2200);
  });
  let touchX = null;
  viewport.addEventListener('touchstart', e => { touchX = e.touches[0].clientX; }, { passive: true });
  viewport.addEventListener('touchend', e => {
    if (touchX === null) return;
    const dx = e.changedTouches[0].clientX - touchX;
    touchX = null;
    if (Math.abs(dx) > 60) (dx < 0 ? next : prev)();
  });

  /* Two fingers sideways on the touchpad: left = next, right = back. One gesture turns exactly one slide,
     the inertia after it does not count. */
  const swipe = (forward, backward) => {
    let sum = 0, last = 0, prev = 0, fired = 0;
    addEventListener('wheel', e => {
      if (e.ctrlKey || Math.abs(e.deltaX) <= Math.abs(e.deltaY) * 1.2) return;
      e.preventDefault();
      const now = e.timeStamp, dx = e.deltaX * (e.deltaMode === 1 ? 30 : 1), gap = now - last, rising = Math.abs(dx) > Math.abs(prev) * 1.7 + 10;
      /* a new gesture needs a real pause or a clear new acceleration; frame drops do not count as a pause */
      if (gap > 420 || (fired && rising && now - fired > 350)) { sum = 0; fired = 0; }
      last = now; prev = dx;
      if (fired) return;
      sum += dx;
      if (Math.abs(sum) > 60) { fired = now; (sum > 0 ? forward : backward)(); }
    }, { passive: false });
  };
  swipe(() => next(), () => prev());

  /* ---------- Start ---------- */
  if (params.get('print') === 'cards') { buildCards(); document.body.classList.add('print-cards'); }
  const fromHash = parseInt((location.hash || '').replace('#', ''), 10);
  startAt = Number.isFinite(fromHash) ? fromHash - 1 : 0;
  /* Prepare everything once on opening: build models, compile shaders, compute morphs.
     Takes one to two seconds, after that nothing stutters during the talk. */
  async function loadAll() {
    const el = document.createElement('div');
    el.className = 'loader';
    el.innerHTML = '<div><img alt=""><p>' + say('loading') + '</p><i><b></b></i></div>';
    if (ASSETS.logo) el.querySelector('img').src = ASSETS.logo; else el.querySelector('img').remove();
    document.body.appendChild(el);
    const bar = el.querySelector('b'), todo = slides.map((x, k) => k).filter(k => scenesOf(k).length), morphs = Object.keys(MORPH).map(Number), all = todo.length + morphs.length + 1;
    let done = 0;
    const breathe = () => new Promise(r => { bar.style.transform = `scaleX(${++done / all})`; const t = setTimeout(r, 60); requestAnimationFrame(() => requestAnimationFrame(() => { clearTimeout(t); r(); })); });
    try {
      await breathe();
      for (const k of todo) { const list = build3D(k); await Promise.race([Promise.all(list.map(h => h.ready)), new Promise(r => setTimeout(r, 4000))]); list.forEach(h => h.warm()); await breathe(); }
      if (PX) {
        await Promise.race([PX.loaded(), new Promise(r => setTimeout(r, 3000))]);
        const hold = async list => { for (const k of list) if (slides[k] && !reliefPool.has(k) && slides[k].querySelector('.relief')) { reliefPool.set(k, buildReliefs(k)); await Promise.all(reliefPool.get(k).map(h => h.prepared)); } };
        for (const k of morphs) {
          await hold([k - 1, k]); morphTarget(k, true);
          reliefPool.forEach((list, q) => { if (q < k && Math.abs(q - startAt) > 1) { list.forEach(h => h.destroy()); reliefPool.delete(q); } });   /* browsers allow only a few WebGL contexts */
          await breathe();
        }
        await hold([startAt, startAt + 1]);
        PX.prime(Math.max(0, Math.min(N - 1, startAt)), [...targets.values()][0]); primed = true;
      }
    } catch (e) { console.warn('preload incomplete', e); }
    loading = false;
    go(startAt);
    el.classList.add('off');
    setTimeout(() => el.remove(), 450);
  }
  if (!still && !reduced && (PX || Scene3D.ok)) { loading = true; loadAll(); } else go(startAt);
  requestAnimationFrame(() => requestAnimationFrame(() => document.body.classList.remove('no-trans')));
  if (!still && !reduced) setTimeout(caretaker, 4000);
  if (!still) toast(say('keysHint'), 5000);

  /* for the tools (snapshots, checks) and for debugging in the console */
  window.deck = {
    count: N, go, replay, slide: i => slides[i], get index() { return index; }, get busy() { return loading || !!trans; },
    /* resolves when reliefs and models of the current slide are ready to be photographed */
    settled: () => Promise.all([document.fonts.ready].concat(((reliefs.get(index) || {}).list || []).map(h => h.prepared), (pool3D.get(index) || []).map(h => h.ready)))
      .then(() => new Promise(r => setTimeout(r, 350))),
    get quality() { return shared3D ? shared3D.quality : 1; },
  };

  /* ============================================================
     Presenter view: runs in its own window with ?view=presenter
     ============================================================ */
  function setupPresenter() {
    document.body.classList.remove('no-trans');
    document.body.classList.add('presenter');
    document.title = say('presenter') + ' · ' + document.title;
    const pv = document.createElement('div');
    pv.className = 'pv';
    pv.innerHTML = `
      <div class="pv-main">
        <div class="pv-label"><span>${say('current')} <b id="pvCount"></b></span><span class="pv-status" id="pvStatus"></span></div>
        <div class="pv-frame" id="pvCur"></div>
      </div>
      <div class="pv-side">
        <div><div class="pv-label"><span>${say('upNext')}</span></div><div class="pv-frame" id="pvNext"></div></div>
        <div class="pv-timer">
          <div class="pv-time" id="pvElapsed">00:00</div>
          <div class="pv-sub">${say('goal', { goal: clock(GOAL_SECONDS), max: clock(TOTAL_SECONDS) })} <span id="pvTarget">–</span></div>
          <div class="pv-bar"><i id="pvBar"></i></div>
          <div class="pv-row">
            <button id="pvStart">${say('timerStart')}</button><button id="pvReset">${say('timerReset')}</button><button id="pvBlack">${say('black')}</button>
            <span class="pv-clock" id="pvClock"></span>
          </div>
        </div>
      </div>
      <div class="pv-notes" id="pvNotes"></div>`;
    document.body.appendChild(pv);
    const $ = id => document.getElementById(id);
    let cur = 0, t0 = null, black = false;
    const opener = window.opener && !window.opener.closed ? window.opener : null;

    function render(frame, i) {
      frame.innerHTML = '';
      if (i < 0 || i >= N) { frame.innerHTML = '<div style="display:grid;place-items:center;height:100%;color:var(--dim)">' + say('end') + '</div>'; return; }
      const st = document.createElement('div');
      st.className = 'pv-stage static';
      const clone = slides[i].cloneNode(true);
      clone.classList.add('active');
      clone.removeAttribute('aria-hidden');
      clone.querySelectorAll('canvas').forEach(c => c.remove());
      clone.querySelectorAll('.relief').forEach(r => r.classList.remove('pixel-relief-active'));
      clone.querySelectorAll('[data-at]').forEach(e => e.classList.add('on'));
      st.appendChild(clone);
      frame.appendChild(st);
      st.style.transform = `scale(${frame.clientWidth / 1920})`;
    }
    function show(i, fromOpener) {
      cur = Math.max(0, Math.min(N - 1, i | 0));
      const s = slides[cur];
      $('pvCount').textContent = `${cur + 1} / ${N} · ${s.dataset.label}`;
      $('pvTarget').textContent = s.dataset.time ? s.dataset.time + ' min' : '–';
      render($('pvCur'), cur);
      render($('pvNext'), cur + 1);
      const pts = s.querySelector('.card-points');
      const notes = s.querySelector('.notes');
      $('pvNotes').innerHTML = (pts ? `<ul>${pts.innerHTML}</ul>` : '') + (notes ? notes.innerHTML : '');
      $('pvNotes').scrollTop = 0;
      if (!fromOpener) {
        if (t0 === null && cur > 0) startTimer();
        if (opener) opener.postMessage({ app: 'deck', type: 'go', index: cur }, '*');
      }
    }
    function startTimer() { t0 = Date.now(); $('pvStart').textContent = say('timerRuns'); }
    function tick() {
      const now = new Date();
      $('pvClock').textContent = now.toLocaleTimeString(DECK.lang || 'en', { hour: '2-digit', minute: '2-digit' });
      const sec = t0 === null ? 0 : Math.floor((Date.now() - t0) / 1000);
      $('pvElapsed').textContent = String(Math.floor(sec / 60)).padStart(2, '0') + ':' + String(sec % 60).padStart(2, '0');
      $('pvElapsed').classList.toggle('over', sec > TOTAL_SECONDS);
      $('pvBar').style.width = Math.min(100, sec / TOTAL_SECONDS * 100) + '%';
      $('pvBar').style.background = sec > GOAL_SECONDS ? 'var(--warn)' : '';   /* yellow past the goal time: start wrapping up */
    }
    setInterval(tick, 500);
    tick();
    $('pvStart').onclick = () => { if (t0 === null) startTimer(); };
    $('pvReset').onclick = () => { t0 = null; $('pvStart').textContent = say('timerStart'); tick(); };
    const sendBlack = () => {
      black = !black;
      $('pvBlack').textContent = black ? say('showSlide') : say('black');
      if (opener) opener.postMessage({ app: 'deck', type: 'black', on: black }, '*');
    };
    $('pvBlack').onclick = sendBlack;

    const status = $('pvStatus');
    if (opener) { status.textContent = say('connected'); status.classList.add('ok'); }
    else status.textContent = say('notConnected');

    addEventListener('message', e => {
      const d = e.data || {};
      if (d.app !== 'deck' || e.source !== opener) return;
      if (d.type === 'slide') show(d.index, true);
    });
    addEventListener('keydown', e => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      switch (e.key) {
        case 'ArrowRight': case 'ArrowDown': case 'PageDown': case ' ': case 'Enter': show(cur + (e.shiftKey && e.key === ' ' ? -1 : 1)); break;
        case 'ArrowLeft': case 'ArrowUp': case 'PageUp': case 'Backspace': show(cur - 1); break;
        case 'Home': show(0); break;
        case 'End': show(N - 1); break;
        case 'b': case 'B': case '.': sendBlack(); break;
        case 'r': case 'R': if (opener) opener.postMessage({ app: 'deck', type: 'replay' }, '*'); break;
        default: return;
      }
      e.preventDefault();
    });
    addEventListener('resize', () => show(cur, true));
    const h = parseInt((location.hash || '').replace('#', ''), 10);
    show(Number.isFinite(h) ? h - 1 : 0, true);
    if (opener) opener.postMessage({ app: 'deck', type: 'hello' }, '*');
  }
})();
