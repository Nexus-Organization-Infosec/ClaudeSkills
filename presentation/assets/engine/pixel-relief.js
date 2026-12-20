/* PixelRelief: shows a photo, logo or text as a fine WebGL pixel relief that tilts towards the mouse and lifts pixels at the cursor.
   - builds up from a point: a front runs outwards from origin, every pixel jumps forward and settles
   - level of detail follows the screen size (minCellPx): as fine as possible without moire
   - transparent mode for pixel text over pictures, onBuilt callback, fixed pixel density, releases its WebGL context */
(function () {
  const DEFAULTS = {
    source: null, background: '#212326', size: 0.86, depth: 0.045, tiltX: 0.42, tiltY: 0.24,
    lift: 1.5, liftRadius: 0.2, drift: 0.05, intro: 2200, startAfter: null, fit: 'cover',
    portraitZoom: 1.9, brightness: 1.12, minLuminance: 0.03, maxDpr: 2, pixelRatio: 0, click: true,
    origin: [0.5, 0.5],   // where the build-up starts, share of width and height (like a click)
    minCellPx: 3.6,       // smallest pixel size on screen; 0 = use the image as it is
    transparent: false,   // transparent background, e.g. for text over a photo
    sharp: false,         // after the build-up the pixels lie down flat and a front turns them into the real picture underneath
    onSharp: null,        // called with true when the picture below may be shown, false when it must be hidden
    spark: '',            // colour of the front, e.g. '#FFD23F'
    instant: false,       // sharp at once (stills, print, reduced motion)
    onBuilt: null,        // called once when the picture is complete
  };

  const VERTEX = `
    attribute vec2 a_grid; attribute vec3 a_color; attribute vec2 a_extra;
    uniform vec2 u_view; uniform vec2 u_offset; uniform float u_cell; uniform vec2 u_rot; uniform vec2 u_mouse;
    uniform float u_hover; uniform float u_intro; uniform float u_depth; uniform float u_size; uniform float u_lift; uniform float u_radius;
    uniform vec2 u_origin; uniform float u_maxd; uniform float u_out; uniform float u_flat; uniform float u_front; uniform float u_lay; uniform float u_full;
    uniform vec4 u_waves[8];
    varying vec3 v_color; varying float v_mix; varying float v_pop; varying float v_spark;
    void main() {
      vec2 base = u_offset + (a_grid + 0.5) * u_cell;
      vec2 c = u_view * 0.5;
      vec3 p = vec3(base - c, (a_extra.x - u_flat) * u_depth);
      vec2 dm = base - u_mouse;
      float r = u_view.y * u_radius;
      p.z += u_depth * u_lift * u_hover * exp(-dot(dm, dm) / (r * r));
      for (int i = 0; i < 8; i++) {
        vec4 w = u_waves[i];
        if (w.z < 0.0 || w.z > 2.4) continue;
        float d = length(base - w.xy) / u_view.x;
        float front = (d - w.z * 0.75) / 0.06;
        p.z += u_depth * 5.0 * w.w * exp(-front * front) * exp(-w.z * 1.6) * (0.7 + 0.6 * a_extra.y);
      }
      float dist = length(base - u_origin) / u_maxd;
      float t = clamp((u_intro * 1.32 - dist - a_extra.y * 0.12) / 0.16, 0.0, 1.0);
      float pop = sin(t * 3.14159265);
      p.z += u_depth * 4.0 * pop;
      float cy = cos(u_rot.y), sy = sin(u_rot.y);
      p = vec3(p.x * cy + p.z * sy, p.y, -p.x * sy + p.z * cy);
      float cx = cos(u_rot.x), sx = sin(u_rot.x);
      p = vec3(p.x, p.y * cx - p.z * sx, p.y * sx + p.z * cx);
      float focal = u_view.x * 1.2;
      float s = focal / max(focal - p.z, 1.0);
      vec2 clip = (c + p.xy * s) / u_view * 2.0 - 1.0;
      gl_Position = vec4(clip.x, -clip.y, clamp(-p.z / (focal * 2.0), -1.0, 1.0), 1.0);
      float o = clamp((u_out * 1.4 - a_extra.y) / 0.4, 0.0, 1.0);   /* dissolve in random order */
      if (u_front > 0.5) o = smoothstep(0.0, 1.0, (u_out * 1.27 - dist - a_extra.y * 0.13) / 0.13);   /* as a front from the origin */
      v_spark = u_front * o * (1.0 - o) * 4.0 * step(0.80, fract(a_extra.y * 7.0));
      gl_PointSize = max(1.0, u_cell * s * mix(u_size, u_full, clamp(u_lay * 1.9 - a_extra.y * 0.9, 0.0, 1.0)) * (0.2 + 0.8 * t) * (1.0 - 0.7 * o));
      v_color = a_color;
      v_mix = t * (1.0 - o);
      v_pop = pop;
    }`;
  const FRAGMENT = `
    precision mediump float;
    uniform vec3 u_bg; uniform vec3 u_spark; uniform float u_bright; uniform float u_alpha;
    varying vec3 v_color; varying float v_mix; varying float v_pop; varying float v_spark;
    void main() {
      if (v_mix < 0.01) discard;
      vec3 col = min(v_color * u_bright + v_pop * 0.18, 1.0);
      col = mix(col, u_spark, v_spark * 0.85);
      if (u_alpha > 0.5) gl_FragColor = vec4(col * v_mix, v_mix);
      else gl_FragColor = vec4(mix(u_bg, col, v_mix), 1.0);
    }`;
  const hexToRgb = hex => {
    const v = parseInt(hex.replace('#', ''), 16);
    return [(v >> 16 & 255) / 255, (v >> 8 & 255) / 255, (v & 255) / 255];
  };

  function mount(container, userOptions) {
    const o = Object.assign({}, DEFAULTS, userOptions || {});
    const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const canvas = document.createElement('canvas');
    canvas.className = 'pixel-relief';
    canvas.setAttribute('aria-hidden', 'true');
    Object.assign(canvas.style, { position: 'absolute', inset: '0', width: '100%', height: '100%', display: 'block', pointerEvents: 'none', zIndex: '0' });
    let gl = null;
    try { gl = o.source && canvas.getContext('webgl', { antialias: false, alpha: !!(o.transparent || o.sharp), premultipliedAlpha: true, powerPreference: 'high-performance' }); } catch (e) { gl = null; }
    if (!gl) {
      container.classList.add('pixel-relief-fallback');
      return { destroy() {}, wave() {}, begin() {}, pause() {}, stamp() {}, dissolve() {}, prepared: Promise.resolve() };
    }
    container.insertBefore(canvas, container.firstChild);
    container.classList.add('pixel-relief-active');

    const compile = (type, code) => {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, code);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
      return shader;
    };
    const program = gl.createProgram();
    gl.attachShader(program, compile(gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    gl.useProgram(program);
    const uni = {};
    ['u_view', 'u_offset', 'u_cell', 'u_rot', 'u_mouse', 'u_hover', 'u_intro', 'u_depth', 'u_size', 'u_bg', 'u_bright',
      'u_lift', 'u_radius', 'u_waves', 'u_origin', 'u_maxd', 'u_alpha', 'u_out', 'u_flat', 'u_front', 'u_spark', 'u_lay', 'u_full']
      .forEach(n => { uni[n] = gl.getUniformLocation(program, n); });
    const bg = hexToRgb(o.background);
    gl.uniform3f(uni.u_bg, bg[0], bg[1], bg[2]);
    gl.uniform1f(uni.u_bright, o.brightness);
    gl.uniform1f(uni.u_lift, o.lift);
    gl.uniform1f(uni.u_radius, o.liftRadius);
    gl.uniform1f(uni.u_size, o.size);
    gl.uniform1f(uni.u_alpha, o.transparent || o.sharp ? 1 : 0);
    gl.uniform1f(uni.u_front, o.sharp ? 1 : 0);
    const sp = hexToRgb(o.spark || '#ffffff');
    gl.uniform3f(uni.u_spark, sp[0], sp[1], sp[2]);
    gl.uniform1f(uni.u_flat, o.transparent ? 1 : 0);   /* text: no depth offset, so it matches the real text exactly */
    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);
    if (o.transparent || o.sharp) {
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.clearColor(0, 0, 0, 0);
    } else {
      gl.clearColor(bg[0], bg[1], bg[2], 1);
    }

    let cols = 0, rows = 0, count = 0, width = 0, height = 0, dpr = 1;
    let visible = true, running = false, destroyed = false, introStart = null, built = false, outStart = null, outDur = 800;
    let pointer = { x: 0.5, y: 0.5, inside: false };
    let mouse = { x: -1e5, y: -1e5 };
    let hover = 0, rotX = 0, rotY = 0;
    const waves = [];
    /* sharp: two values run from 0 to 1. flat lays the relief down exactly onto the picture, out dissolves the pixels above it. */
    const run1 = { flat: { v: 0, a: 0, b: 0, t: 0, d: 0 }, out: { v: 0, a: 0, b: 0, t: 0, d: 0 } };
    const tween = (k, to, ms, wait) => { const r = run1[k]; r.a = r.v; r.b = to; r.t = performance.now() + (wait || 0); r.d = ms; };
    const value = (k, now) => { const r = run1[k], x = r.d ? Math.min(1, Math.max(0, (now - r.t) / r.d)) : 1; r.v = r.a + (r.b - r.a) * (k === 'flat' ? x * x * (3 - 2 * x) : x); return r.v; };
    let front = o.origin, steps = [];
    const later = (f, ms) => steps.push(setTimeout(() => { if (!destroyed) f(); }, ms));
    const picture = on => { if (typeof o.onSharp === 'function') o.onSharp(on); };
    const sharpen = () => { tween('flat', 1, 1100); later(() => { picture(true); tween('out', 1, 1600); }, 1130); };
    if (o.sharp && (o.instant || reduced)) { run1.flat.v = run1.flat.b = run1.out.v = run1.out.b = 1; }

    const image = new Image();
    image.src = o.source;

    const upload = () => {
      let w = image.naturalWidth, h = image.naturalHeight;
      if (o.minCellPx > 0) {
        /* as many columns as the screen can show cleanly */
        const rect = container.getBoundingClientRect();
        const want = Math.max(48, Math.round(rect.width * (devicePixelRatio || 1) / o.minCellPx));
        if (want < w) { h = Math.max(1, Math.round(h * want / w)); w = want; }
      }
      cols = w;
      rows = h;
      const off = document.createElement('canvas');
      off.width = cols;
      off.height = rows;
      const ctx = off.getContext('2d', { willReadFrequently: true });
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';
      ctx.drawImage(image, 0, 0, cols, rows);
      const px = ctx.getImageData(0, 0, cols, rows).data;
      const data = new Float32Array(cols * rows * 7);
      let n = 0;
      for (let y = 0; y < rows; y++) {
        for (let x = 0; x < cols; x++) {
          const i = (y * cols + x) * 4;
          const r = px[i] / 255, g = px[i + 1] / 255, b = px[i + 2] / 255;
          const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
          if ((!o.sharp && lum < o.minLuminance) || px[i + 3] < 128) continue;
          data[n] = x; data[n + 1] = y; data[n + 2] = r; data[n + 3] = g; data[n + 4] = b; data[n + 5] = o.transparent ? 1 : lum; data[n + 6] = Math.random();
          n += 7;
        }
      }
      count = n / 7;
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ARRAY_BUFFER, data.subarray(0, n), gl.STATIC_DRAW);
      [['a_grid', 2, 0], ['a_color', 3, 8], ['a_extra', 2, 20]].forEach(([name, size, offset]) => {
        const loc = gl.getAttribLocation(program, name);
        gl.enableVertexAttribArray(loc);
        gl.vertexAttribPointer(loc, size, gl.FLOAT, false, 28, offset);
      });
    };

    const resize = () => {
      dpr = o.pixelRatio || Math.min(o.maxDpr, devicePixelRatio || 1);
      width = container.clientWidth;
      height = container.clientHeight;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      gl.viewport(0, 0, canvas.width, canvas.height);
    };

    const cellSize = () => {
      if (o.fit === 'contain') return Math.min(width / cols, height / rows);
      if (width < height) return (width / cols) * o.portraitZoom;
      return Math.max(width / cols, height / rows) * (1.03 - 0.03 * run1.flat.v);
    };

    let calm = false;   /* calm: draw the finished picture, not tilted */
    const frame = now => {
      if (destroyed || !visible) { running = false; return; }
      render(now);
      requestAnimationFrame(frame);
    };
    const render = now => {
      const drift = reduced || calm ? 0 : Math.sin(now / 3800) * o.drift;
      rotY += ((pointer.x - 0.5) * o.tiltX + drift - rotY) * 0.06;
      rotX += ((pointer.y - 0.5) * -o.tiltY - rotX) * 0.06;
      hover += ((pointer.inside ? 1 : 0) - hover) * 0.08;
      let intro = 1;
      if (!reduced && !calm && o.intro > 0) {
        const x = introStart === null ? 0 : Math.min(1, (now - introStart) / o.intro);
        intro = 1 - Math.pow(1 - x, 1.7);
      }
      if (!built && !calm && intro >= 1) {
        built = true;
        if (typeof o.onBuilt === 'function') setTimeout(o.onBuilt, 0);
        if (o.sharp) { if (o.instant || reduced) picture(true); else later(sharpen, 120); }
      }
      const flat = calm ? 0 : value('flat', now), out = calm ? 0 : value('out', now);
      if (o.sharp && out >= 1 && !calm) { gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); return; }   /* only the picture is left */
      const cell = cellSize();
      const W = canvas.width, H = canvas.height;
      const ox = front[0] * width * dpr, oy = front[1] * height * dpr;
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.uniform2f(uni.u_view, W, H);
      gl.uniform2f(uni.u_offset, (width - cols * cell) / 2 * dpr, (height - rows * cell) / 2 * dpr);
      gl.uniform1f(uni.u_cell, cell * dpr);
      gl.uniform2f(uni.u_rot, rotX * (1 - flat), rotY * (1 - flat));
      gl.uniform1f(uni.u_lay, flat); gl.uniform1f(uni.u_full, 1 + 1.4 / (cell * dpr));   /* gaps close, one pixel after the other */
      gl.uniform2f(uni.u_mouse, mouse.x * dpr, mouse.y * dpr);
      gl.uniform1f(uni.u_hover, hover);
      gl.uniform1f(uni.u_intro, intro);
      gl.uniform1f(uni.u_out, o.sharp ? out : outStart === null ? 0 : Math.min(1, (now - outStart) / outDur));
      gl.uniform1f(uni.u_depth, width * o.depth * dpr * (1 - flat));
      gl.uniform2f(uni.u_origin, ox, oy);
      gl.uniform1f(uni.u_maxd, Math.max(Math.hypot(ox, oy), Math.hypot(W - ox, oy), Math.hypot(ox, H - oy), Math.hypot(W - ox, H - oy)) || 1);
      for (let i = waves.length - 1; i >= 0; i--) if (now - waves[i].at > 2400) waves.splice(i, 1);
      const packed = new Float32Array(32).fill(-1);
      waves.forEach((w, i) => {
        packed.set([w.x * dpr, w.y * dpr, (now - w.at) / 1000, reduced ? 0.4 : 1], i * 4);
      });
      gl.uniform4fv(uni.u_waves, packed);
      gl.drawArrays(gl.POINTS, 0, count);
    };
    const run = () => {
      if (running || !count || destroyed) return;
      running = true;
      requestAnimationFrame(frame);
    };

    /* screen pixels to stage pixels (the stage is scaled by CSS) */
    const local = event => {
      const rect = container.getBoundingClientRect();
      const kx = rect.width ? (width || container.clientWidth) / rect.width : 1;
      const ky = rect.height ? (height || container.clientHeight) / rect.height : 1;
      return { rect, x: (event.clientX - rect.left) * kx, y: (event.clientY - rect.top) * ky };
    };
    const onMove = event => {
      const p = local(event);
      pointer = { x: (event.clientX - p.rect.left) / p.rect.width, y: (event.clientY - p.rect.top) / p.rect.height, inside: true };
      mouse = { x: p.x, y: p.y };
    };
    const onLeave = () => { pointer = { x: 0.5, y: 0.5, inside: false }; };
    const wave = (x, y) => {
      const now = performance.now();
      for (let i = waves.length - 1; i >= 0; i--) if (now - waves[i].at > 2400) waves.splice(i, 1);
      if (waves.length < 8) waves.push({ x, y, at: now });   /* never cut off running waves */
    };
    const onClick = event => {
      const p = local(event);
      if (!o.sharp || o.instant || reduced) { wave(p.x, p.y); return; }
      if (!built) return;
      /* the picture turns back into pixels from the point that was clicked, the wave runs, then it gets sharp again */
      steps.forEach(clearTimeout); steps = [];
      const from = run1.out.v;
      front = [p.x / width, p.y / height];
      if (from > 0) { run1.out.v = Math.min(run1.out.v, 0.98); tween('out', 0, 420); }
      later(() => { picture(false); tween('flat', 0, 450); wave(p.x, p.y); }, from > 0 ? 430 : 0);
      later(sharpen, from > 0 ? 2100 : 1700);
    };
    container.addEventListener('pointermove', onMove);
    container.addEventListener('pointerleave', onLeave);
    if (o.click) container.addEventListener('click', onClick);
    addEventListener('resize', resize);
    const observer = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; if (visible && !(o.hold && !begun)) run(); });
    observer.observe(container);

    let loaded = false, begun = false;
    const ready = image.complete && image.naturalWidth ? Promise.resolve() : new Promise((resolve, reject) => {
      image.addEventListener('load', resolve, { once: true });
      image.addEventListener('error', reject, { once: true });
    });
    const prepared = ready.then(() => {
      if (destroyed) return;
      upload();
      resize();
      loaded = true;
      if (o.hold && !begun) return;   /* prepared, waits for begin() */
      Promise.resolve(o.startAfter).then(() => { introStart = performance.now(); });
      run();
    }).catch(() => {
      canvas.remove();
      container.classList.remove('pixel-relief-active');
      container.classList.add('pixel-relief-fallback');
      if (typeof o.onBuilt === 'function') o.onBuilt();
    });

    return {
      wave(x, y) { wave(x == null ? width / 2 : x, y == null ? height / 2 : y); },
      dissolve(ms) { outDur = ms || 800; outStart = performance.now(); },
      begin(intro, ratio) { begun = true; if (intro !== undefined) o.intro = intro; if (ratio) o.pixelRatio = ratio; if (!loaded) return; resize(); introStart = performance.now(); run(); },
      pause() { visible = false; },
      prepared,
      /* draw the current picture (with still: the finished, upright one) into a slide picture */
      stamp(g, still) {
        if (!loaded || destroyed) return;
        const keep = [rotX, rotY, hover];
        if (still) { calm = true; rotX = rotY = hover = 0; }
        render(performance.now());
        g.drawImage(canvas, container.offsetLeft, container.offsetTop, container.offsetWidth, container.offsetHeight);
        if (still) { calm = false; [rotX, rotY, hover] = keep; }
      },
      destroy() {
        if (destroyed) return;
        destroyed = true;
        steps.forEach(clearTimeout);
        observer.disconnect();
        container.removeEventListener('pointermove', onMove);
        container.removeEventListener('pointerleave', onLeave);
        container.removeEventListener('click', onClick);
        removeEventListener('resize', resize);
        canvas.remove();
        container.classList.remove('pixel-relief-active');
        const lose = gl.getExtension('WEBGL_lose_context');
        if (lose) lose.loseContext();
      },
    };
  }
  window.PixelRelief = { mount, defaults: DEFAULTS };
})();
