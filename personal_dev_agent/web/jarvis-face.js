/* JARVIS v2.0 procedural 3D holographic particle talking-face engine (images.jpg aesthetic, zero external deps). */
(() => {
  const TARGET_STATES = ['idle', 'listening', 'thinking', 'speaking', 'muted'];

  const PALETTES = {
    idle: {
      bright: '#A5F3FC',
      mid: '#38BDF8',
      deep: '#1D4ED8',
      glowRgba: 'rgba(56, 189, 248, 0.16)',
      accent: '#38BDF8',
    },
    listening: {
      bright: '#A7F3D0',
      mid: '#34F5C5',
      deep: '#0E7490',
      glowRgba: 'rgba(52, 245, 197, 0.18)',
      accent: '#34F5C5',
    },
    thinking: {
      bright: '#FDE68A',
      mid: '#F5B942',
      deep: '#0EA5E9',
      glowRgba: 'rgba(245, 185, 66, 0.16)',
      accent: '#F5B942',
    },
    speaking: {
      bright: '#E0F7FF',
      mid: '#25E2FF',
      deep: '#2998FF',
      glowRgba: 'rgba(37, 226, 255, 0.22)',
      accent: '#25E2FF',
    },
    muted: {
      bright: '#FDA4AF',
      mid: '#F05D6C',
      deep: '#475569',
      glowRgba: 'rgba(240, 93, 108, 0.12)',
      accent: '#F05D6C',
    },
  };

  const REGION_CRANIUM = 0;
  const REGION_BROW = 1;
  const REGION_EYE = 2;
  const REGION_NOSE = 3;
  const REGION_CHEEK = 4;
  const REGION_LIP_UPPER = 5;
  const REGION_LIP_LOWER = 6;
  const REGION_JAW = 7;
  const REGION_NECK = 8;

  function mulberry32(seed) {
    let a = seed >>> 0;
    return () => {
      a |= 0;
      a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function gaussian(rng) {
    const u1 = Math.max(1e-6, rng());
    const u2 = rng();
    return Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2);
  }

  function buildFaceGeometry() {
    const rng = mulberry32(20261208);
    const maxPts = 2700;
    const baseX = new Float32Array(maxPts);
    const baseY = new Float32Array(maxPts);
    const baseZ = new Float32Array(maxPts);
    const size = new Float32Array(maxPts);
    const alpha = new Float32Array(maxPts);
    const region = new Uint8Array(maxPts);
    const tier = new Uint8Array(maxPts); // 0=deep, 1=mid, 2=bright
    let count = 0;

    function pushPoint(x, y, z, reg, rSize, rAlpha) {
      if (count >= maxPts) return;
      baseX[count] = x;
      baseY[count] = y;
      baseZ[count] = z;
      region[count] = reg;
      size[count] = rSize;
      const a = Math.max(0.16, Math.min(1.0, rAlpha));
      alpha[count] = a;
      tier[count] = a > 0.78 ? 2 : a > 0.48 ? 1 : 0;
      count += 1;
    }

    function addBand(x0, y0, z0, x1, y1, z1, n, spread, reg, sBase, aBase) {
      for (let i = 0; i < n; i += 1) {
        const t = n <= 1 ? 0.5 : i / (n - 1);
        const px = x0 + (x1 - x0) * t + gaussian(rng) * spread;
        const py = y0 + (y1 - y0) * t + gaussian(rng) * spread * 0.85;
        const pz = z0 + (z1 - z0) * t + gaussian(rng) * spread * 0.75;
        pushPoint(px, py, pz, reg, sBase * (0.72 + rng() * 0.62), aBase * (0.72 + rng() * 0.35));
      }
    }

    function addEllipse(cx, cy, cz, rx, ry, rz, a0, a1, n, spread, reg, sBase, aBase) {
      for (let i = 0; i < n; i += 1) {
        const t = n <= 1 ? 0.5 : i / (n - 1);
        const ang = a0 + (a1 - a0) * t;
        const px = cx + rx * Math.cos(ang) + gaussian(rng) * spread;
        const py = cy + ry * Math.sin(ang) + gaussian(rng) * spread * 0.85;
        const pz = cz + rz * Math.cos(ang) + gaussian(rng) * spread * 0.8;
        pushPoint(px, py, pz, reg, sBase * (0.7 + rng() * 0.65), aBase * (0.72 + rng() * 0.35));
      }
    }

    // 1. Cranium & forehead dome + halo shell (~620 pts)
    for (let i = 0; i < 510; i += 1) {
      const u = rng() * Math.PI * 2;
      const v = Math.acos(2 * rng() - 1);
      const sx = Math.sin(v) * Math.cos(u);
      const sy = Math.cos(v);
      const sz = Math.sin(v) * Math.sin(u);
      if (sz < -0.14 && sy > -0.22) continue; // front-facing hemisphere bias
      const rScale = 0.67 + gaussian(rng) * 0.024;
      const px = sx * 0.56 * rScale;
      const py = sy * 0.75 * rScale - 0.14;
      const pz = sz * 0.52 * rScale;
      const frontFade = Math.max(0.2, (pz + 0.38) * 0.9);
      pushPoint(px, py, pz, REGION_CRANIUM, 0.8 + rng() * 0.62, Math.min(0.7, 0.25 + frontFade * 0.4));
    }
    addEllipse(0, -0.44, 0.22, 0.34, 0.16, 0.08, Math.PI, Math.PI * 2, 110, 0.024, REGION_CRANIUM, 1.0, 0.55);

    // 2. Forehead & brow ridges (~240 pts)
    addEllipse(-0.19, -0.18, 0.35, 0.15, 0.045, 0.05, Math.PI * 1.05, Math.PI * 1.94, 95, 0.014, REGION_BROW, 1.25, 0.92);
    addEllipse(0.19, -0.18, 0.35, 0.15, 0.045, 0.05, Math.PI * 1.06, Math.PI * 1.95, 95, 0.014, REGION_BROW, 1.25, 0.92);
    addBand(-0.08, -0.15, 0.37, 0.08, -0.15, 0.37, 50, 0.018, REGION_BROW, 1.1, 0.72);

    // 3. Eyes: sockets, upper/lower lids, irises (~260 pts)
    for (const side of [-1, 1]) {
      const ex = side * 0.185;
      const ey = -0.105;
      const ez = 0.335;
      addEllipse(ex, ey, ez, 0.088, 0.036, 0.025, 0, Math.PI * 2, 76, 0.008, REGION_EYE, 1.22, 0.95);
      addEllipse(ex, ey, ez + 0.018, 0.028, 0.028, 0.01, 0, Math.PI * 2, 30, 0.005, REGION_EYE, 1.35, 0.98);
      addEllipse(ex, ey + 0.012, ez - 0.01, 0.115, 0.058, 0.02, 0.1, Math.PI - 0.1, 24, 0.012, REGION_EYE, 0.95, 0.52);
    }

    // 4. Nose bridge, tip & nostrils (~200 pts)
    addBand(0.0, -0.13, 0.36, 0.0, 0.08, 0.495, 86, 0.012, REGION_NOSE, 1.3, 0.95);
    addBand(-0.028, -0.09, 0.34, -0.042, 0.08, 0.42, 32, 0.014, REGION_NOSE, 1.05, 0.68);
    addBand(0.028, -0.09, 0.34, 0.042, 0.08, 0.42, 32, 0.014, REGION_NOSE, 1.05, 0.68);
    addEllipse(0.0, 0.095, 0.465, 0.078, 0.032, 0.03, 0, Math.PI, 50, 0.009, REGION_NOSE, 1.22, 0.88);

    // 5. Cheekbones & mid-face contour (~360 pts)
    for (const side of [-1, 1]) {
      addBand(side * 0.12, -0.01, 0.36, side * 0.34, 0.05, 0.22, 92, 0.032, REGION_CHEEK, 1.0, 0.58);
      addBand(side * 0.10, 0.10, 0.38, side * 0.32, 0.22, 0.20, 88, 0.034, REGION_CHEEK, 0.96, 0.50);
    }

    // 6. Upper lip & Cupid's bow (~150 pts)
    addBand(-0.145, 0.235, 0.355, -0.04, 0.218, 0.405, 52, 0.006, REGION_LIP_UPPER, 1.32, 0.98);
    addBand(-0.04, 0.218, 0.405, 0.04, 0.218, 0.405, 46, 0.005, REGION_LIP_UPPER, 1.36, 1.0);
    addBand(0.04, 0.218, 0.405, 0.145, 0.235, 0.355, 52, 0.006, REGION_LIP_UPPER, 1.32, 0.98);

    // 7. Lower lip (~150 pts)
    addBand(-0.135, 0.248, 0.352, 0.0, 0.278, 0.402, 75, 0.007, REGION_LIP_LOWER, 1.32, 0.98);
    addBand(0.0, 0.278, 0.402, 0.135, 0.248, 0.352, 75, 0.007, REGION_LIP_LOWER, 1.32, 0.98);

    // 8. Chin & mandibular jawline (~280 pts)
    addEllipse(0.0, 0.425, 0.315, 0.135, 0.068, 0.06, 0.1 * Math.PI, 0.9 * Math.PI, 100, 0.013, REGION_JAW, 1.24, 0.92);
    addBand(-0.12, 0.445, 0.30, -0.35, 0.20, 0.10, 90, 0.016, REGION_JAW, 1.14, 0.80);
    addBand(0.12, 0.445, 0.30, 0.35, 0.20, 0.10, 90, 0.016, REGION_JAW, 1.14, 0.80);

    // 9. Neck column fading downward (~180 pts)
    for (let i = 0; i < 180; i += 1) {
      const ang = (rng() - 0.5) * Math.PI * 1.15;
      const t = rng();
      const ny = 0.46 + t * 0.40;
      const rNeck = 0.21 + t * 0.05;
      const px = Math.sin(ang) * rNeck + gaussian(rng) * 0.022;
      const pz = Math.cos(ang) * 0.16 - 0.02 + gaussian(rng) * 0.022;
      const fade = Math.max(0.18, 0.62 * (1 - t * 0.72));
      pushPoint(px, ny, pz, REGION_NECK, 0.92 + rng() * 0.45, fade);
    }

    return {
      count,
      baseX: baseX.subarray(0, count),
      baseY: baseY.subarray(0, count),
      baseZ: baseZ.subarray(0, count),
      size: size.subarray(0, count),
      alpha: alpha.subarray(0, count),
      region: region.subarray(0, count),
      tier: tier.subarray(0, count),
    };
  }

  function createSpriteSet(palette) {
    const colors = [palette.deep, palette.mid, palette.bright];
    return colors.map((hex, idx) => {
      const sprite = document.createElement('canvas');
      const dim = 32;
      sprite.width = dim;
      sprite.height = dim;
      const sctx = sprite.getContext('2d');
      if (sctx) {
        const half = dim / 2;
        const grad = sctx.createRadialGradient(half, half, 0, half, half, half);
        grad.addColorStop(0, '#FFFFFF');
        grad.addColorStop(0.16, '#FFFFFF');
        grad.addColorStop(idx === 2 ? 0.36 : 0.30, hex);
        grad.addColorStop(0.64, hex + '30');
        grad.addColorStop(1, hex + '00');
        sctx.fillStyle = grad;
        sctx.fillRect(0, 0, dim, dim);
      }
      return sprite;
    });
  }

  function createFaceController() {
    const geom = buildFaceGeometry();
    const order = new Uint16Array(geom.count);
    const projX = new Float32Array(geom.count);
    const projY = new Float32Array(geom.count);
    const projZ = new Float32Array(geom.count);
    const projR = new Float32Array(geom.count);
    const projA = new Float32Array(geom.count);
    for (let i = 0; i < geom.count; i += 1) order[i] = i;

    const spritesByState = {};
    let canvas = null;
    let ctx = null;
    let width = 320;
    let height = 220;
    let dpr = 1;

    let currentState = 'idle';
    let rafId = 0;
    let paused = false;
    let lastTime = 0;
    let elapsed = 0;

    let rmsTarget = 0;
    let tokenTarget = 0;
    let mouthOpen = 0;
    let blinkTimer = 3.2;
    let blinkAmount = 0;

    let pointerYaw = 0;
    let pointerPitch = 0;
    let targetYaw = 0;
    let targetPitch = 0;

    const prefersReducedMotion = () => Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);

    function ensureSprites(stateName) {
      if (!spritesByState[stateName]) {
        spritesByState[stateName] = createSpriteSet(PALETTES[stateName] || PALETTES.idle);
      }
      return spritesByState[stateName];
    }

    function syncCanvasSize() {
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();
      const nextW = Math.max(180, Math.round(rect.width || canvas.width || 320));
      const nextH = Math.max(140, Math.round(rect.height || canvas.height || 220));
      const nextDpr = Math.min(window.devicePixelRatio || 1, 2);
      if (nextW !== width || nextH !== height || nextDpr !== dpr || canvas.width !== Math.round(nextW * nextDpr)) {
        width = nextW;
        height = nextH;
        dpr = nextDpr;
        canvas.width = Math.round(width * dpr);
        canvas.height = Math.round(height * dpr);
      }
    }

    function renderFrame(dt) {
      if (!ctx || !canvas) return;
      syncCanvasSize();

      const t = elapsed;
      const palette = PALETTES[currentState] || PALETTES.idle;
      const sprites = ensureSprites(currentState);

      // Update spring-smoothed mouth, blink, and parallax
      tokenTarget = Math.max(0, tokenTarget - dt * 4.8);
      const targetMouth = currentState === 'muted' ? 0 : Math.max(rmsTarget, tokenTarget);
      const smooth = 1 - Math.exp(-18 * Math.min(0.1, dt));
      mouthOpen += (targetMouth - mouthOpen) * smooth;
      if (mouthOpen < 0.004 && targetMouth === 0) mouthOpen = 0;

      pointerYaw += (targetYaw - pointerYaw) * Math.min(1, dt * 6);
      pointerPitch += (targetPitch - pointerPitch) * Math.min(1, dt * 6);

      blinkTimer -= dt;
      if (blinkTimer <= 0) {
        blinkTimer = 3.8 + ((Math.sin(t * 1.7) + 1) * 1.3);
      }
      if (blinkTimer < 0.16) {
        blinkAmount = Math.sin((blinkTimer / 0.16) * Math.PI);
      } else {
        blinkAmount = 0;
      }

      // Three-quarter profile like images.jpg + gentle idle breathing
      const baseYaw = -0.34 + pointerYaw + (currentState === 'listening' ? 0.04 : 0) + Math.sin(t * 0.45) * 0.03;
      const basePitch = 0.04 + pointerPitch + Math.sin(t * 0.7) * 0.015 - mouthOpen * 0.03;
      const cosY = Math.cos(baseYaw);
      const sinY = Math.sin(baseYaw);
      const cosP = Math.cos(basePitch);
      const sinP = Math.sin(basePitch);

      const scale = Math.min(width * 0.44, height * 0.62);
      const cx = width * 0.51;
      const cy = height * 0.48 + (currentState === 'idle' ? Math.sin(t * 1.25) * 1.6 : 0);

      for (let i = 0; i < geom.count; i += 1) {
        let x = geom.baseX[i];
        let y = geom.baseY[i];
        let z = geom.baseZ[i];
        const reg = geom.region[i];

        if (reg === REGION_EYE && blinkAmount > 0.01) {
          y = -0.105 + (y + 0.105) * (1 - blinkAmount * 0.85);
        } else if (reg === REGION_LIP_UPPER && mouthOpen > 0.005) {
          y -= mouthOpen * 0.022;
          z += mouthOpen * 0.016;
        } else if (reg === REGION_LIP_LOWER && mouthOpen > 0.005) {
          y += mouthOpen * 0.092;
          z -= mouthOpen * 0.02;
        } else if (reg === REGION_JAW && mouthOpen > 0.005) {
          const factor = y > 0.34 ? 0.68 : 0.36;
          y += mouthOpen * 0.068 * factor;
          z -= mouthOpen * 0.015 * factor;
        } else if (currentState === 'thinking' && (reg === REGION_CRANIUM || reg === REGION_BROW)) {
          const ripple = Math.sin(t * 3.4 + x * 6 + y * 5) * 0.012;
          x += ripple;
          z += ripple * 0.5;
        }

        // Yaw then pitch rotation
        const rx = x * cosY + z * sinY;
        const rz1 = -x * sinY + z * cosY;
        const ry = y * cosP - rz1 * sinP;
        const rz = y * sinP + rz1 * cosP;

        const persp = 2.4 / (2.4 - rz * 0.72);
        projX[i] = cx + rx * scale * persp;
        projY[i] = cy + ry * scale * persp;
        projZ[i] = rz;
        projR[i] = geom.size[i] * persp * (0.95 + (rz + 0.5) * 0.25);
        projA[i] = Math.min(1, geom.alpha[i] * (0.68 + (rz + 0.5) * 0.38));
      }

      // Draw frame
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      const bgGrad = ctx.createRadialGradient(cx, cy, 4, cx, cy, Math.max(width, height) * 0.58);
      bgGrad.addColorStop(0, palette.glowRgba);
      bgGrad.addColorStop(1, 'rgba(11, 15, 35, 0)');
      ctx.fillStyle = bgGrad;
      ctx.fillRect(0, 0, width, height);

      // State accents behind particles
      if (currentState === 'listening') {
        const pulse = (t * 0.8) % 1;
        ctx.save();
        ctx.strokeStyle = palette.accent;
        ctx.globalAlpha = (1 - pulse) * 0.45;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(cx, cy, Math.min(width, height) * (0.28 + pulse * 0.16), 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      } else if (currentState === 'thinking') {
        ctx.save();
        ctx.strokeStyle = palette.accent;
        ctx.globalAlpha = 0.5;
        ctx.lineWidth = 1.3;
        ctx.setLineDash([7, 5]);
        ctx.beginPath();
        ctx.ellipse(cx, cy - height * 0.08, width * 0.24, height * 0.12, Math.sin(t * 0.6) * 0.14, t * 1.4, t * 1.4 + Math.PI * 1.3);
        ctx.stroke();
        ctx.restore();
      }

      // Draw particles by depth tier without allocating per frame
      for (let i = 0; i < geom.count; i += 1) {
        const px = projX[i];
        const py = projY[i];
        if (px < -12 || px > width + 12 || py < -12 || py > height + 12) continue;
        const sprite = sprites[geom.tier[i]];
        const drawDim = Math.max(2.6, projR[i] * 2.55);
        const reg = geom.region[i];
        const lipBoost = currentState === 'speaking' && (reg === REGION_LIP_UPPER || reg === REGION_LIP_LOWER) ? 1.18 : 1.0;
        ctx.globalAlpha = Math.min(1, (currentState === 'muted' ? projA[i] * 0.6 : projA[i]) * lipBoost);
        ctx.drawImage(sprite, px - drawDim * 0.5, py - drawDim * 0.5, drawDim, drawDim);
      }
      ctx.globalAlpha = 1;

      if (currentState === 'speaking') {
        const barCount = 11;
        const barW = 3;
        const gap = 5;
        const totalW = barCount * barW + (barCount - 1) * gap;
        const startX = cx - totalW * 0.5;
        const baseY = height - 10;
        ctx.fillStyle = palette.accent;
        for (let b = 0; b < barCount; b += 1) {
          const dist = 1 - Math.abs(b - (barCount - 1) / 2) / ((barCount - 1) / 2);
          const amp = 0.18 + mouthOpen * 0.85 * (0.45 + 0.55 * Math.abs(Math.sin(t * 11 + b * 0.9)));
          const bh = Math.max(3, Math.round(amp * (8 + dist * 16)));
          ctx.globalAlpha = 0.78;
          ctx.fillRect(startX + b * (barW + gap), baseY - bh, barW, bh);
        }
        ctx.globalAlpha = 1;
      } else if (currentState === 'muted') {
        ctx.save();
        ctx.strokeStyle = palette.accent;
        ctx.globalAlpha = 0.45;
        ctx.lineWidth = 1.6;
        ctx.setLineDash([5, 4]);
        ctx.beginPath();
        ctx.moveTo(cx - width * 0.16, cy + height * 0.25);
        ctx.lineTo(cx + width * 0.16, cy - height * 0.25);
        ctx.stroke();
        ctx.restore();
      }
    }

    function tick(now) {
      if (paused) {
        rafId = 0;
        return;
      }
      if (!lastTime) lastTime = now;
      const dt = Math.min(0.05, Math.max(0.001, (now - lastTime) / 1000));
      lastTime = now;
      elapsed += dt;
      renderFrame(dt);
      if (prefersReducedMotion()) {
        rafId = 0;
        return;
      }
      rafId = window.requestAnimationFrame(tick);
    }

    function startLoop() {
      if (paused || rafId || !ctx) return;
      if (prefersReducedMotion()) {
        renderFrame(0.016);
        return;
      }
      lastTime = 0;
      rafId = window.requestAnimationFrame(tick);
    }

    function stopLoop() {
      if (rafId) {
        window.cancelAnimationFrame(rafId);
        rafId = 0;
      }
    }

    function attach() {
      canvas = document.getElementById('jarvis-face-canvas');
      if (!canvas) return false;
      ctx = canvas.getContext('2d', {alpha: true});
      if (!ctx) return false;
      syncCanvasSize();

      canvas.addEventListener('pointermove', event => {
        const rect = canvas.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        const nx = (event.clientX - rect.left) / rect.width - 0.5;
        const ny = (event.clientY - rect.top) / rect.height - 0.5;
        targetYaw = Math.max(-0.11, Math.min(0.11, nx * 0.22));
        targetPitch = Math.max(-0.07, Math.min(0.07, ny * 0.14));
      });
      canvas.addEventListener('pointerleave', () => {
        targetYaw = 0;
        targetPitch = 0;
      });

      if (typeof ResizeObserver === 'function') {
        const observer = new ResizeObserver(() => {
          syncCanvasSize();
          renderFrame(0.016);
        });
        observer.observe(canvas);
      }

      document.addEventListener('visibilitychange', () => {
        if (document.hidden) {
          pause();
        } else {
          resume();
        }
      });

      window.addEventListener('jarvis:visibility', event => {
        if (event.detail?.hidden) {
          pause();
        } else {
          resume();
        }
      });

      renderFrame(0.016);
      if (!document.hidden) startLoop();
      return true;
    }

    function setState(nextState) {
      const normalized = TARGET_STATES.includes(nextState) ? nextState : 'idle';
      currentState = normalized;
      if (normalized !== 'speaking') {
        rmsTarget = 0;
      }
      if (normalized === 'muted') {
        rmsTarget = 0;
        tokenTarget = 0;
        mouthOpen = 0;
      }
      const stage = document.getElementById('jarvis-face-stage');
      if (stage) stage.dataset.state = normalized;
      if (paused || prefersReducedMotion()) {
        renderFrame(0.016);
      }
    }

    function setAmplitude(value) {
      const num = Number(value);
      rmsTarget = Number.isFinite(num) ? Math.max(0, Math.min(1, num)) : 0;
      if (paused || prefersReducedMotion()) renderFrame(0.016);
    }

    function pulseToken(delta) {
      if (currentState === 'muted') return;
      const text = String(delta || '');
      if (!text) return;
      const trimmed = text.trim();
      if (!trimmed) {
        tokenTarget = Math.max(tokenTarget, 0.15);
        return;
      }
      if (/^[.!?,;:…]+$/.test(trimmed)) {
        tokenTarget = 0.08;
        return;
      }
      const vowels = (trimmed.match(/[aeiouy]/gi) || []).length;
      const energy = Math.min(0.95, 0.34 + vowels * 0.14);
      tokenTarget = Math.max(tokenTarget, energy);
      if (paused || prefersReducedMotion()) renderFrame(0.016);
    }

    function bargeIn() {
      rmsTarget = 0;
      tokenTarget = 0;
      mouthOpen = 0;
      if (paused || prefersReducedMotion()) renderFrame(0.016);
    }

    function pause() {
      paused = true;
      stopLoop();
    }

    function resume() {
      if (!paused && rafId) return;
      paused = false;
      if (!document.hidden) startLoop();
    }

    const ready = attach();

    return {
      version: '2.0.0',
      ready,
      vertexCount: geom.count,
      getState: () => currentState,
      setState,
      setAmplitude,
      pulseToken,
      bargeIn,
      pause,
      resume,
      isPaused: () => paused,
      renderStaticFrame: () => renderFrame(0.016),
    };
  }

  window.jarvisFace = createFaceController();
})();
