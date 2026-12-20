/* 3D scenes: one entry per data-scene name. How to write them: references/scenes.md of the /presentation skill.
   a.now() is the scene clock in ms, a.instant is true for stills, print and reduced motion (show the final state, return early). */
window.SCENES = {
  headset: {
    fov: 30, tiltX: 0.6, tiltY: 0.2, shadow: 3, exposure: 1.1,
    busy: 3500,   /* ms until the scene is calm; the engine does no background work before that */
    at: 1500,     /* clock position at which a morph hands over (model complete) */
    build(a) {
      const T = a.T;
      a.camera.position.set(0, 1.6, 5.6);
      a.camera.lookAt(0, 1.02, 0);
      return a.load('headset', 2.15, { rotY: 0.55 }).then(model => {
        if (!model) return;
        const std = (color, metalness, roughness, more) => new T.MeshStandardMaterial(Object.assign({ color, metalness, roughness }, more || {}));
        const ring = std(a.colors.accentD, 0.2, 0.4, { emissive: a.colors.accent, emissiveIntensity: a.instant ? 1.4 : 0 });
        const look = { 'Cushion': std(0x262B30, 0, 0.85), 'Black-1': std(0x6B747C, 0.6, 0.34), 'Black-2': std(0x3A4249, 0.45, 0.42), 'Connector': std(0xC6CCD2, 0.9, 0.2), 'GlowBlue': ring };
        model.traverse(o => { if (o.isMesh && look[o.material.name]) o.material = look[o.material.name]; });
        a.root.add(model);
        a.assemble(model, { mode: 'vortex', axis: [0, 1, 0], dur: 620, fly: 720, px: 2.1, count: 80000 });
        if (a.instant) return;
        const b0 = a.now();
        a.anims.push(ms => {   /* after the build-up: something that means something. Here: an incoming call, the rings light up. */
          const t = ms - b0 - 2200;
          ring.emissiveIntensity = t < 0 ? 0 : 1.4 * Math.min(1, t / 300);
          model.rotation.z = t > 0 && t < 900 ? Math.sin(t / 28) * 0.02 * (1 - t / 900) : 0;
        });
      });
    },
  },
};

/* Own pixel icons, 12 x 12: g accent, w light, d dark accent
window.ICONS = { heart: ['............', '..gg....gg..', ...] }; */
