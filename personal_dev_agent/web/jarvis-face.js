/* JARVIS v2.1 sculpted 3D holographic particle talking-face engine (images.jpg aesthetic, zero external deps). */
(() => {
  const TARGET_STATES = ['idle', 'listening', 'thinking', 'speaking', 'muted'];

  const PALETTES = {
    idle: {
      bright: '#C4F7FF',
      mid: '#2BE4FF',
      deep: '#1D5CD6',
      glowRgba: 'rgba(37, 226, 255, 0.16)',
      accent: '#2BE4FF',
    },
    listening: {
      bright: '#CCFBF1',
      mid: '#34F5C5',
      deep: '#0E7490',
      glowRgba: 'rgba(52, 245, 197, 0.19)',
      accent: '#34F5C5',
    },
    thinking: {
      bright: '#FEF3C7',
      mid: '#F5B942',
      deep: '#0284C7',
      glowRgba: 'rgba(245, 185, 66, 0.17)',
      accent: '#F5B942',
    },
    speaking: {
      bright: '#ECFEFF',
      mid: '#25E2FF',
      deep: '#2998FF',
      glowRgba: 'rgba(37, 226, 255, 0.24)',
      accent: '#25E2FF',
    },
    muted: {
      bright: '#FFE4E6',
      mid: '#F05D6C',
      deep: '#475569',
      glowRgba: 'rgba(240, 93, 108, 0.13)',
      accent: '#F05D6C',
    },
  };

  const REGION_CRANIUM = 0;
  const REGION_BROW = 1;
  const REGION_EYE_UPPER = 2;
  const REGION_EYE_LOWER = 3;
  const REGION_IRIS = 4;
  const REGION_NOSE = 5;
  const REGION_CHEEK = 6;
  const REGION_LIP_UPPER = 7;
  const REGION_LIP_LOWER = 8;
  const REGION_JAW = 9;
  const REGION_NECK = 10;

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

  function gauss2d(dx, dy, sx, sy) {
    return Math.exp(-(dx * dx) / (2 * sx * sx) - (dy * dy) / (2 * sy * sy));
  }

  // Parametric anatomical heightmap z(x, y) for the front-facing bust
  function sampleFacialDepth(x, y) {
    const jawNarrow = y > 0.02 ? 1 - Math.min(0.42, (y - 0.02) * 0.62) : 1;
    const rx = 0.45 * jawNarrow;
    const ry = 0.63;
    const r2 = (x * x) / (rx * rx) + ((y + 0.05) * (y + 0.05)) / (ry * ry);
    let z = r2 < 1.0 ? Math.sqrt(Math.max(0, 1.0 - r2)) * 0.42 : -0.08 * Math.sqrt(Math.max(0, r2 - 1.0));

    // Forehead & brow shelf
    z += 0.045 * gauss2d(Math.abs(x) - 0.14, y + 0.21, 0.14, 0.055);
    // Deep orbital eye sockets
    z -= 0.082 * gauss2d(Math.abs(x) - 0.175, y + 0.105, 0.075, 0.042);
    // Nasal bridge, tip protrusion, and alar wings
    z += 0.085 * gauss2d(x, y + 0.02, 0.042, 0.11);
    z += 0.125 * gauss2d(x, y - 0.085, 0.048, 0.045);
    z += 0.042 * gauss2d(Math.abs(x) - 0.055, y - 0.085, 0.028, 0.026);
    // Zygomatic cheekbones
    z += 0.055 * gauss2d(Math.abs(x) - 0.225, y - 0.02, 0.095, 0.075);
    // Upper/lower mouth mound, philtrum groove, and chin prominence
    z += 0.062 * gauss2d(x, y - 0.23, 0.125, 0.072);
    z -= 0.018 * gauss2d(x, y - 0.165, 0.02, 0.032);
    z -= 0.028 * gauss2d(x, y - 0.315, 0.07, 0.024);
    z += 0.078 * gauss2d(x, y - 0.405, 0.085, 0.055);
    return z;
  }

  function buildFaceGeometry() {
    const rng = mulberry32(20261210);
    const maxPts = 3200;
    const baseX = new Float32Array(maxPts);
    const baseY = new Float32Array(maxPts);
    const baseZ = new Float32Array(maxPts);
    const size = new Float32Array(maxPts);
    const alpha = new Float32Array(maxPts);
    const region = new Uint8Array(maxPts);
    const tier = new Uint8Array(maxPts); // 0=deep, 1=mid, 2=bright
    let count = 0;

    function pushPoint(x, y, z, reg, pSize, pAlpha) {
      if (count >= maxPts) return;
      baseX[count] = x;
      baseY[count] = y;
      baseZ[count] = z;
      region[count] = reg;
      size[count] = pSize;
      const a = Math.max(0.14, Math.min(1.0, pAlpha));
      alpha[count] = a;
      tier[count] = a > 0.76 ? 2 : a > 0.44 ? 1 : 0;
      count += 1;
    }

    function addCurve(fn, n, spread, reg, sBase, aBase) {
      for (let i = 0; i < n; i += 1) {
        const t = n <= 1 ? 0.5 : i / (n - 1);
        const pt = fn(t);
        const px = pt[0] + gaussian(rng) * spread;
        const py = pt[1] + gaussian(rng) * spread * 0.85;
        const pz = (pt[2] !== undefined ? pt[2] : sampleFacialDepth(px, py)) + gaussian(rng) * spread * 0.7;
        pushPoint(px, py, pz, reg, sBase * (0.72 + rng() * 0.62), aBase * (0.74 + rng() * 0.34));
      }
    }

    // 1. Sculpted front-facing cranial & mid-face surface point cloud (~1,100 pts)
    for (let i = 0; i < 1250; i += 1) {
      const sy = -0.66 + rng() * 1.12;
      const jawNarrow = sy > 0.02 ? 1 - Math.min(0.45, (sy - 0.02) * 0.64) : 1;
      const maxX = 0.46 * jawNarrow * Math.sqrt(Math.max(0.05, 1 - Math.pow((sy + 0.08) / 0.64, 2)));
      const sx = (rng() * 2 - 1) * maxX;
      // Sparse inside deep eye interior so hooded eyelids stand out crisply
      const inEyeHole = Math.abs(Math.abs(sx) - 0.175) < 0.055 && Math.abs(sy + 0.105) < 0.026;
      if (inEyeHole && rng() < 0.82) continue;

      const sz = sampleFacialDepth(sx, sy);
      if (sz < 0.02) continue;
      // Emphasize temples, cheeks, jawline contour, and forehead
      const edgeBias = Math.abs(sx) / Math.max(0.12, maxX);
      const reg = sy < -0.25 ? REGION_CRANIUM : sy > 0.31 ? REGION_JAW : REGION_CHEEK;
      const a = (0.30 + edgeBias * 0.34 + sz * 0.45) * (0.72 + rng() * 0.36);
      pushPoint(sx, sy, sz, reg, 0.82 + rng() * 0.58, Math.min(0.84, a));
    }

    // 2. Ethereal back-cranial / temporal dome shell for 3D hologram volume (~360 pts)
    for (let i = 0; i < 420; i += 1) {
      const u = rng() * Math.PI * 2;
      const v = Math.acos(2 * rng() - 1);
      const sx = Math.sin(v) * Math.cos(u) * 0.46;
      const sy = Math.cos(v) * 0.59 - 0.12;
      const sz = Math.sin(v) * Math.sin(u) * 0.44;
      if (sz > 0.16 && sy > -0.25) continue;
      if (sy > 0.28) continue;
      const lum = Math.max(0.16, 0.38 + sz * 0.35);
      pushPoint(sx, sy, sz, REGION_CRANIUM, 0.76 + rng() * 0.48, lum);
    }

    // 3. Sculpted Brow Ridges & Glabella (~240 pts)
    for (const side of [-1, 1]) {
      addCurve(
        t => {
          const x = side * (0.065 + t * 0.215);
          const arch = Math.sin(t * Math.PI) * 0.038;
          const y = -0.172 - arch + t * 0.014;
          return [x, y, sampleFacialDepth(x, y) + 0.012];
        },
        95,
        0.012,
        REGION_BROW,
        1.18,
        0.92,
      );
      // Sub-brow shadow taper
      addCurve(
        t => {
          const x = side * (0.075 + t * 0.195);
          const y = -0.152 - Math.sin(t * Math.PI) * 0.028;
          return [x, y, sampleFacialDepth(x, y) + 0.006];
        },
        25,
        0.01,
        REGION_BROW,
        0.95,
        0.65,
      );
    }

    // 4. Hooded Anatomical Eyes: Upper Lid, Crease, Lower Lid & Glowing Iris (~320 pts)
    for (const side of [-1, 1]) {
      const cxEye = side * 0.175;
      const cyEye = -0.104;
      // Upper eyelid lash line (crisp anatomical arch)
      addCurve(
        t => {
          const x = cxEye + (t - 0.5) * 0.145 * side;
          const y = cyEye - Math.sin(t * Math.PI) * 0.026;
          return [x, y, sampleFacialDepth(x, y) + 0.018];
        },
        56,
        0.005,
        REGION_EYE_UPPER,
        1.12,
        0.84,
      );
      // Upper orbital crease
      addCurve(
        t => {
          const x = cxEye + (t - 0.5) * 0.155 * side;
          const y = cyEye - 0.014 - Math.sin(t * Math.PI) * 0.024;
          return [x, y, sampleFacialDepth(x, y) + 0.012];
        },
        32,
        0.007,
        REGION_EYE_UPPER,
        0.92,
        0.58,
      );
      // Lower eyelid rim
      addCurve(
        t => {
          const x = cxEye + (t - 0.5) * 0.135 * side;
          const y = cyEye + 0.006 + Math.sin(t * Math.PI) * 0.018;
          return [x, y, sampleFacialDepth(x, y) + 0.012];
        },
        34,
        0.005,
        REGION_EYE_LOWER,
        0.98,
        0.66,
      );
      // Subtle iris ring nestled under upper lid
      for (let i = 0; i < 20; i += 1) {
        const ang = rng() * Math.PI * 2;
        const rad = 0.011 + rng() * 0.011;
        const px = cxEye + Math.cos(ang) * rad;
        const py = cyEye - 0.002 + Math.sin(ang) * rad * 0.82;
        if (py < cyEye - 0.020) continue;
        pushPoint(px, py, sampleFacialDepth(px, py) + 0.022, REGION_IRIS, 0.96, 0.72);
      }
    }

    // 5. Sculpted Nasal Bridge, Dorsum Highlight, Tip & Nostrils (~230 pts)
    addCurve(
      t => {
        const y = -0.145 + t * 0.235;
        const bridge = sampleFacialDepth(0, y) + 0.015;
        return [0, y, bridge];
      },
      75,
      0.011,
      REGION_NOSE,
      1.26,
      0.96,
    );
    for (const side of [-1, 1]) {
      addCurve(
        t => {
          const y = -0.11 + t * 0.19;
          const x = side * (0.026 + t * 0.024);
          return [x, y, sampleFacialDepth(x, y) + 0.008];
        },
        36,
        0.012,
        REGION_NOSE,
        0.96,
        0.66,
      );
      // Subtle nostril wing curvature
      addCurve(
        t => {
          const ang = t * Math.PI;
          const x = side * (0.028 + Math.sin(ang) * 0.044);
          const y = 0.088 + (1 - Math.cos(ang)) * 0.012;
          return [x, y, sampleFacialDepth(x, y) + 0.014];
        },
        24,
        0.006,
        REGION_NOSE,
        1.14,
        0.84,
      );
    }

    // 6. Sculpted Lips (Upper Cupid's Bow, Mouth Parting Line, Lower Lip Cushion) (~290 pts)
    addCurve(
      t => {
        const s = (t - 0.5) * 2; // -1..1
        const x = s * 0.132;
        const bow = Math.exp(-Math.pow((Math.abs(s) - 0.26) / 0.16, 2)) * 0.015;
        const centerDip = Math.exp(-Math.pow(s / 0.11, 2)) * 0.008;
        const y = 0.228 - bow + centerDip + s * s * 0.014;
        return [x, y, sampleFacialDepth(x, y) + 0.018];
      },
      95,
      0.006,
      REGION_LIP_UPPER,
      1.2,
      0.95,
    );
    // Natural mouth parting shadow/ridge
    addCurve(
      t => {
        const s = (t - 0.5) * 2;
        const x = s * 0.135;
        const y = 0.244 + s * s * 0.007;
        return [x, y, sampleFacialDepth(x, y) + 0.012];
      },
      75,
      0.004,
      REGION_LIP_UPPER,
      1.08,
      0.86,
    );
    // Rounded lower lip highlight
    addCurve(
      t => {
        const s = (t - 0.5) * 2;
        const x = s * 0.122;
        const fullness = Math.cos(s * Math.PI * 0.5) * 0.026;
        const y = 0.252 + fullness;
        return [x, y, sampleFacialDepth(x, y) + 0.022];
      },
      105,
      0.006,
      REGION_LIP_LOWER,
      1.24,
      0.96,
    );

    // 7. Mandibular Jawline, Cheek Contour & Chin Prominence (~290 pts)
    addCurve(
      t => {
        const ang = (t - 0.5) * Math.PI * 0.92;
        const x = Math.sin(ang) * 0.37;
        const y = 0.425 - Math.pow(Math.abs(Math.sin(ang)), 1.55) * 0.30;
        const z = sampleFacialDepth(x, y) - Math.pow(Math.abs(Math.sin(ang)), 1.4) * 0.08;
        return [x, y, z + 0.015];
      },
      175,
      0.014,
      REGION_JAW,
      1.16,
      0.86,
    );
    // Chin cluster
    for (let i = 0; i < 65; i += 1) {
      const px = gaussian(rng) * 0.055;
      const py = 0.398 + gaussian(rng) * 0.028;
      pushPoint(px, py, sampleFacialDepth(px, py) + 0.016, REGION_JAW, 1.12, 0.88);
    }

    // 8. Sternocleidomastoid Neck Column & Shoulder Taper (~240 pts)
    for (let i = 0; i < 240; i += 1) {
      const ang = (rng() - 0.5) * Math.PI * 1.18;
      const t = rng();
      const ny = 0.43 + t * 0.44;
      const rNeck = 0.20 + t * t * 0.10;
      const px = Math.sin(ang) * rNeck + gaussian(rng) * 0.018;
      const pz = Math.cos(ang) * 0.16 - 0.03 + gaussian(rng) * 0.018;
      const fade = Math.max(0.14, 0.68 * (1 - t * 0.78));
      pushPoint(px, ny, pz, REGION_NECK, 0.86 + rng() * 0.44, fade);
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
        grad.addColorStop(idx === 2 ? 0.22 : 0.16, '#FFFFFF');
        grad.addColorStop(idx === 2 ? 0.42 : 0.34, hex);
        grad.addColorStop(0.68, hex + '26');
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
    let width = 420;
    let height = 520;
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
      const nextW = Math.max(180, Math.round(rect.width || canvas.width || 420));
      const nextH = Math.max(140, Math.round(rect.height || canvas.height || 520));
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
      tokenTarget = Math.max(0, tokenTarget - dt * 4.5);
      const targetMouth = currentState === 'muted' ? 0 : Math.max(rmsTarget, tokenTarget);
      const smooth = 1 - Math.exp(-19 * Math.min(0.1, dt));
      mouthOpen += (targetMouth - mouthOpen) * smooth;
      if (mouthOpen < 0.004 && targetMouth === 0) mouthOpen = 0;

      pointerYaw += (targetYaw - pointerYaw) * Math.min(1, dt * 6);
      pointerPitch += (targetPitch - pointerPitch) * Math.min(1, dt * 6);

      blinkTimer -= dt;
      if (blinkTimer <= 0) {
        blinkTimer = 3.4 + ((Math.sin(t * 1.9) + 1) * 1.4);
      }
      blinkAmount = blinkTimer < 0.16 ? Math.sin((blinkTimer / 0.16) * Math.PI) : 0;

      // Iconic three-quarter holographic angle (images.jpg aesthetic) + gentle micro-motion
      const stateYawOffset = currentState === 'listening' ? 0.05 : currentState === 'speaking' ? Math.sin(t * 1.6) * 0.025 : 0;
      const baseYaw = -0.36 + pointerYaw + stateYawOffset + Math.sin(t * 0.42) * 0.032;
      const basePitch = 0.035 + pointerPitch + Math.sin(t * 0.68) * 0.016 - mouthOpen * 0.026;
      const cosY = Math.cos(baseYaw);
      const sinY = Math.sin(baseYaw);
      const cosP = Math.cos(basePitch);
      const sinP = Math.sin(basePitch);

      const scale = Math.min(width * 0.58, height * 0.50);
      const cx = width * 0.51;
      const cy = height * 0.46 + (currentState === 'idle' ? Math.sin(t * 1.2) * 1.8 : 0);
      const scanWave = ((t * 0.28) % 1.8) - 0.85;

      for (let i = 0; i < geom.count; i += 1) {
        let x = geom.baseX[i];
        let y = geom.baseY[i];
        let z = geom.baseZ[i];
        const reg = geom.region[i];

        if (reg === REGION_EYE_UPPER && blinkAmount > 0.01) {
          y += blinkAmount * 0.024;
        } else if (reg === REGION_IRIS && blinkAmount > 0.45) {
          // Eyelid briefly veils iris at blink peak
          z -= 0.02;
        } else if (reg === REGION_LIP_UPPER && mouthOpen > 0.005) {
          const centerWeight = Math.max(0.15, 1 - Math.abs(x) / 0.14);
          y -= mouthOpen * 0.024 * centerWeight;
          z += mouthOpen * 0.012 * centerWeight;
        } else if (reg === REGION_LIP_LOWER && mouthOpen > 0.005) {
          const centerWeight = Math.max(0.2, 1 - Math.abs(x) / 0.14);
          y += mouthOpen * 0.088 * centerWeight;
          z -= mouthOpen * 0.022 * centerWeight;
        } else if (reg === REGION_JAW && mouthOpen > 0.005) {
          const factor = y > 0.30 ? 0.72 : 0.34;
          y += mouthOpen * 0.068 * factor;
          z -= mouthOpen * 0.018 * factor;
        } else if (currentState === 'thinking' && (reg === REGION_CRANIUM || reg === REGION_BROW)) {
          const ripple = Math.sin(t * 3.8 + x * 7 + y * 6) * 0.011;
          x += ripple;
          z += ripple * 0.5;
        }

        const rx = x * cosY + z * sinY;
        const rz1 = -x * sinY + z * cosY;
        const ry = y * cosP - rz1 * sinP;
        const rz = y * sinP + rz1 * cosP;

        const persp = 2.55 / (2.55 - rz * 0.72);
        projX[i] = cx + rx * scale * persp;
        projY[i] = cy + ry * scale * persp;
        projZ[i] = rz;
        projR[i] = geom.size[i] * persp * (0.92 + (rz + 0.45) * 0.28);

        const depthFade = Math.max(0.16, Math.min(1.0, 0.56 + rz * 0.92));
        const scanBoost = currentState === 'muted' ? 0 : Math.max(0, 1 - Math.abs(y - scanWave) * 7.5) * 0.22;
        projA[i] = Math.min(1, geom.alpha[i] * depthFade + scanBoost);
      }

      // Draw frame
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      // Soft midnight hologram glow aura behind bust
      const bgGrad = ctx.createRadialGradient(cx, cy - height * 0.04, 6, cx, cy, Math.max(width, height) * 0.56);
      bgGrad.addColorStop(0, palette.glowRgba);
      bgGrad.addColorStop(0.65, 'rgba(11, 15, 35, 0.14)');
      bgGrad.addColorStop(1, 'rgba(7, 11, 18, 0)');
      ctx.fillStyle = bgGrad;
      ctx.fillRect(0, 0, width, height);

      // Subtle holographic frame ticks & state rings
      ctx.save();
      ctx.strokeStyle = palette.accent;
      ctx.globalAlpha = 0.16;
      ctx.lineWidth = 1;
      const ringR = Math.min(width, height) * 0.40;
      ctx.setLineDash([4, 10]);
      ctx.beginPath();
      ctx.arc(cx, cy, ringR, -Math.PI * 0.85, -Math.PI * 0.15);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(cx, cy, ringR, Math.PI * 0.15, Math.PI * 0.85);
      ctx.stroke();
      ctx.restore();

      if (currentState === 'listening') {
        const pulse = (t * 0.85) % 1;
        ctx.save();
        ctx.strokeStyle = palette.accent;
        ctx.globalAlpha = (1 - pulse) * 0.48;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(cx, cy, Math.min(width, height) * (0.26 + pulse * 0.19), 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      } else if (currentState === 'thinking') {
        ctx.save();
        ctx.strokeStyle = palette.accent;
        ctx.globalAlpha = 0.52;
        ctx.lineWidth = 1.4;
        ctx.setLineDash([8, 6]);
        ctx.beginPath();
        ctx.ellipse(cx, cy - height * 0.08, scale * 0.52, scale * 0.22, Math.sin(t * 0.6) * 0.14, t * 1.45, t * 1.45 + Math.PI * 1.35);
        ctx.stroke();
        ctx.restore();
      }

      // Additive photon particle blending makes eyes, nose ridge & lips glow like a true 3D hologram
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      for (let i = 0; i < geom.count; i += 1) {
        const px = projX[i];
        const py = projY[i];
        if (px < -12 || px > width + 12 || py < -12 || py > height + 12) continue;
        const sprite = sprites[geom.tier[i]];
        const reg = geom.region[i];
        const drawDim = Math.max(2.3, projR[i] * 2.45);
        const lipBoost = currentState === 'speaking' && (reg === REGION_LIP_UPPER || reg === REGION_LIP_LOWER) ? 1.24 : 1.0;
        const irisBoost = reg === REGION_IRIS && blinkAmount < 0.35 ? 1.04 : 1.0;
        ctx.globalAlpha = Math.min(1, (currentState === 'muted' ? projA[i] * 0.55 : projA[i]) * lipBoost * irisBoost);
        ctx.drawImage(sprite, px - drawDim * 0.5, py - drawDim * 0.5, drawDim, drawDim);
      }
      ctx.restore();
      ctx.globalAlpha = 1;

      if (currentState === 'speaking') {
        const barCount = 15;
        const barW = 3;
        const gap = 5;
        const totalW = barCount * barW + (barCount - 1) * gap;
        const startX = cx - totalW * 0.5;
        const baseY = height - 14;
        ctx.fillStyle = palette.accent;
        for (let b = 0; b < barCount; b += 1) {
          const dist = 1 - Math.abs(b - (barCount - 1) / 2) / ((barCount - 1) / 2);
          const amp = 0.2 + mouthOpen * 0.85 * (0.42 + 0.58 * Math.abs(Math.sin(t * 11 + b * 0.85)));
          const bh = Math.max(3, Math.round(amp * (9 + dist * 19)));
          ctx.globalAlpha = 0.84;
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
        ctx.moveTo(cx - width * 0.16, cy + height * 0.24);
        ctx.lineTo(cx + width * 0.16, cy - height * 0.24);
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
        targetYaw = Math.max(-0.14, Math.min(0.14, nx * 0.26));
        targetPitch = Math.max(-0.08, Math.min(0.08, ny * 0.16));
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
      const energy = Math.min(0.95, 0.36 + vowels * 0.14);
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
      version: '2.1.0',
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
