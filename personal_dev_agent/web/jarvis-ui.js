/* JARVIS P5 UI: streaming chat, voice orb/mic controls, tool activity & approval cards, tunnel status. */
(() => {
  const el = id => document.getElementById(id);
  const node = (tag, text, className) => {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (className) item.className = className;
    return item;
  };

  let voiceAvailable = false;
  let voiceMuted = false;
  let orbState = 'idle';
  let streamingController = null;
  let recognition = null;
  let listeningActive = false;
  let voicePollTimer = null;
  let toolsLoaded = false;
  let splashDismissed = false;
  let splashExitTimer = null;

  const prefersReducedMotion = () => Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);

  function stepDetailText(stepId, payload) {
    if (stepId === 'kernel') return 'Initializing local zero-cost runtime…';
    if (stepId === 'server') return 'Verifying loopback core API…';
    if (stepId === 'ollama') {
      return payload?.ollama_available
        ? 'Local Ollama runtime online'
        : 'Ollama offline — mock fallback ready';
    }
    if (stepId === 'tools') {
      const count = Number(payload?.tool_count ?? 29);
      return `Loaded ${count} policy-gated tools`;
    }
    if (stepId === 'voice') {
      return payload?.voice_available
        ? 'Voice service online'
        : 'Voice sidecar offline — text ready';
    }
    return 'System online · ₹0 local workspace ready';
  }

  function setSplashProgress({percent, label, detail, activeStepId, steps} = {}) {
    const splashEl = el('jarvis-splash');
    if (!splashEl || splashDismissed) return;
    const clamped = Math.max(0, Math.min(100, Math.round(Number(percent ?? 0))));
    const bar = el('jarvis-splash-bar');
    if (bar) bar.style.setProperty('--jarvis-boot-progress', String(clamped / 100));
    const track = el('jarvis-splash-track');
    if (track) track.setAttribute('aria-valuenow', String(clamped));
    const percentEl = el('jarvis-splash-percent');
    if (percentEl) percentEl.textContent = `${clamped}%`;
    const stageEl = el('jarvis-splash-stage');
    if (stageEl && typeof label === 'string' && label) stageEl.textContent = label;
    const detailEl = el('jarvis-splash-detail');
    if (detailEl && typeof detail === 'string') detailEl.textContent = detail;

    const dotsWrap = el('jarvis-splash-dots');
    if (dotsWrap) {
      const statusById = new Map();
      if (Array.isArray(steps)) {
        for (const item of steps) {
          if (item?.id) statusById.set(item.id, item.status);
        }
      }
      const dots = Array.from(dotsWrap.querySelectorAll('.splash-dot'));
      const activeIdx = activeStepId
        ? dots.findIndex(dot => dot.dataset.step === activeStepId)
        : -1;
      dots.forEach((dot, idx) => {
        const stepId = dot.dataset.step || '';
        const srvStatus = statusById.get(stepId);
        dot.classList.remove('is-done', 'is-active', 'is-fallback');
        if (activeStepId && stepId === activeStepId) {
          dot.classList.add('is-active');
        } else if (activeIdx >= 0 && idx < activeIdx) {
          dot.classList.add(srvStatus === 'fallback' || srvStatus === 'optional' ? 'is-fallback' : 'is-done');
        } else if (srvStatus === 'done' && clamped === 100) {
          dot.classList.add('is-done');
        }
      });
    }
  }

  function dismissSplash(immediate = false) {
    const splashEl = el('jarvis-splash');
    if (!splashEl || splashDismissed) return;
    setSplashProgress({
      percent: 100,
      label: 'SYSTEM ONLINE',
      detail: 'System online · ₹0 local workspace ready',
      activeStepId: 'ready',
    });
    splashDismissed = true;
    clearTimeout(splashExitTimer);
    splashEl.dataset.state = 'exiting';
    if (immediate || prefersReducedMotion()) {
      splashEl.classList.remove('is-exiting');
      splashEl.hidden = true;
      splashEl.dataset.state = 'done';
      return;
    }
    splashEl.classList.add('is-exiting');
    splashExitTimer = setTimeout(() => {
      splashEl.hidden = true;
      splashEl.dataset.state = 'done';
      window.scrollTo(0, 0);
    }, 350);
  }

  async function fetchBootHealth() {
    if (typeof window.pywebview?.api?.get_boot_status === 'function') {
      return {data: await window.pywebview.api.get_boot_status()};
    }
    const response = await fetch('/api/health/boot', {signal: AbortSignal.timeout(2500)});
    if (response.status === 401) {
      return {unauthorized: true};
    }
    if (!response.ok) {
      throw new Error(`Boot health failed (${response.status})`);
    }
    return {data: await response.json()};
  }

  async function runBootSequence() {
    const splashEl = el('jarvis-splash');
    if (!splashEl || splashDismissed) return;
    const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
    let payload = null;
    for (let attempt = 0; attempt < 4; attempt += 1) {
      if (splashDismissed) return;
      try {
        const res = await fetchBootHealth();
        if (res?.unauthorized) {
          dismissSplash(true);
          return;
        }
        payload = res?.data || null;
        if (payload) break;
      } catch {
        if (attempt < 3) await sleep(300);
      }
    }
    if (splashDismissed) return;
    const steps = Array.isArray(payload?.steps) && payload.steps.length
      ? payload.steps
      : [
          {id: 'kernel', label: 'KERNEL INIT', percent: 15, status: 'done'},
          {id: 'server', label: 'CALIBRATING', percent: 33, status: 'done'},
          {id: 'ollama', label: 'NEURAL CORE', percent: 52, status: 'fallback'},
          {id: 'tools', label: 'TOOL MATRIX', percent: 72, status: 'done'},
          {id: 'voice', label: 'VOICE LINK', percent: 88, status: 'optional'},
          {id: 'ready', label: 'SYSTEM ONLINE', percent: 100, status: 'done'},
        ];
    const stepDelay = prefersReducedMotion() ? 0 : 155;
    for (let idx = 0; idx < steps.length; idx += 1) {
      if (splashDismissed) return;
      const step = steps[idx];
      setSplashProgress({
        percent: step.percent,
        label: step.label,
        detail: payload ? stepDetailText(step.id, payload) : 'Offline standby — local workspace ready',
        activeStepId: step.id,
        steps,
      });
      if (stepDelay > 0 && idx < steps.length - 1) {
        await sleep(stepDelay);
      }
    }
    dismissSplash();
  }

  const ORB_LABELS = {
    idle: 'JARVIS Ready',
    listening: 'Listening',
    thinking: 'Thinking',
    speaking: 'Speaking',
    muted: 'Mic Muted',
  };

  function setOrbState(state, detail = '') {
    const next = voiceMuted && state === 'idle' ? 'muted' : (ORB_LABELS[state] ? state : 'idle');
    orbState = next;
    const orb = el('jarvis-orb');
    if (orb) orb.dataset.state = next;
    const faceStage = el('jarvis-face-stage');
    if (faceStage) faceStage.dataset.state = next;
    window.jarvisFace?.setState?.(next);
    const title = el('jarvis-orb-label');
    if (title) title.textContent = ORB_LABELS[next] || 'JARVIS Ready';
    const stateBadge = el('hud-face-state-badge');
    if (stateBadge) {
      const badgeLabels = {idle: 'STANDBY', listening: 'LISTENING', thinking: 'THINKING', speaking: 'SPEAKING', muted: 'MUTED'};
      stateBadge.textContent = badgeLabels[next] || 'STANDBY';
    }
    const sub = el('jarvis-orb-state');
    if (sub) {
      if (detail) {
        sub.textContent = detail;
      } else if (next === 'muted') {
        sub.textContent = 'Muted · Voice and mic paused';
      } else if (next === 'idle') {
        sub.textContent = voiceAvailable ? 'Idle · Voice service online' : 'Idle · Voice offline (text ready)';
      } else {
        sub.textContent = `${ORB_LABELS[next]} · Active`;
      }
    }
    const micBtn = el('mic-btn');
    if (micBtn) micBtn.setAttribute('aria-pressed', String(next === 'listening'));
    const muteBtn = el('voice-mute-btn');
    if (muteBtn) {
      muteBtn.setAttribute('aria-pressed', String(voiceMuted));
      muteBtn.textContent = voiceMuted ? 'Unmute' : 'Mute';
    }
    const voicePill = el('hud-voice-pill');
    if (voicePill) {
      if (voiceMuted || next === 'muted') {
        voicePill.textContent = 'VOICE: MUTED';
      } else if (next === 'speaking') {
        voicePill.textContent = 'VOICE: SPEAKING';
      } else if (next === 'listening') {
        voicePill.textContent = 'VOICE: LISTENING';
      } else if (voiceAvailable) {
        voicePill.textContent = 'VOICE: ONLINE';
      } else {
        voicePill.textContent = 'VOICE: TEXT READY';
      }
    }
  }

  function applyVoiceStatus(data) {
    if (!data || typeof data !== 'object') return;
    voiceAvailable = Boolean(data.available);
    voiceMuted = Boolean(data.muted);
    if (streamingController) return;
    if (listeningActive) {
      setOrbState('listening', 'Listening for voice input…');
      return;
    }
    const srvState = typeof data.state === 'string' && ORB_LABELS[data.state] ? data.state : 'idle';
    setOrbState(voiceMuted ? 'muted' : srvState);
  }

  async function refreshVoiceStatus() {
    if (!window.jarvisApp?.isAuthenticated()) return;
    try {
      const data = await window.jarvisApp.api('/api/voice/status');
      applyVoiceStatus(data);
    } catch {}
  }

  async function loadTools() {
    if (!window.jarvisApp?.isAuthenticated() || toolsLoaded) return;
    try {
      const data = await window.jarvisApp.api('/api/tools');
      const tools = Array.isArray(data?.tools) ? data.tools : [];
      toolsLoaded = true;
      const countEl = el('available-tools-count');
      if (countEl) countEl.textContent = String(tools.length);
      const listEl = el('available-tools-list');
      if (!listEl) return;
      const fragment = document.createDocumentFragment();
      for (const spec of tools) {
        const card = node('div', undefined, 'tool-spec-item');
        const head = node('div', undefined, 'tool-spec-head');
        head.append(node('strong', spec.name), node('span', spec.risk.replaceAll('_', ' '), `risk-badge risk-${spec.risk}`));
        card.append(head, node('p', spec.description || '', 'tool-spec-desc'));
        fragment.append(card);
      }
      listEl.replaceChildren(fragment);
    } catch {}
  }

  async function loadRemoteSettings() {
    if (!window.jarvisApp?.isAuthenticated()) return;
    const badge = el('remote-badge');
    if (!badge) return;
    try {
      const data = await window.jarvisApp.api('/api/settings/remote');
      if (data?.enabled && data.remote_origin) {
        const provider = data.provider === 'tailscale' ? 'Tailscale HTTPS' : data.provider === 'cloudflare' ? 'Cloudflare HTTPS' : 'Remote HTTPS';
        badge.textContent = `${provider} · Owner login active`;
        badge.hidden = false;
      } else {
        badge.hidden = true;
        badge.textContent = '';
      }
    } catch {
      badge.hidden = true;
    }
  }

  function renderToolActivity(conversation, currentJob) {
    const jobs = conversation?.jobs || [];
    const summaryEl = el('approval-cards-summary');
    const listEl = el('tool-activity-list');
    const countEl = el('tool-activity-count');
    if (!summaryEl || !listEl || !countEl) return;

    const approvalFrag = document.createDocumentFragment();
    const activityFrag = document.createDocumentFragment();
    let totalItems = 0;

    for (const job of jobs) {
      for (const approval of job.approvals || []) {
        totalItems += 1;
        const card = node('div', undefined, `approval-card status-${approval.status}`);
        card.dataset.approvalCardId = approval.id;
        const header = node('div', undefined, 'approval-card-header');
        header.append(node('strong', `Approval · Job ${job.id.slice(0, 8)}`), node('span', approval.status, 'approval-status-pill'));
        card.append(header);
        if (approval.effects) card.append(node('p', approval.effects, 'approval-card-meta'));
        const btn = node('button', `Open review (${approval.status})`);
        btn.type = 'button';
        btn.addEventListener('click', () => void window.jarvisApp.openReview(approval.id));
        card.append(btn);
        approvalFrag.append(card);
      }

      const tools = job.tools || [];
      const evidenceByCall = new Map();
      for (const ev of job.report?.evidence || []) {
        if (ev.call_id) evidenceByCall.set(ev.call_id, ev);
      }
      for (const tool of tools) {
        totalItems += 1;
        const ev = evidenceByCall.get(tool.call_id);
        const item = node('div', undefined, 'tool-activity-item');
        const head = node('div', undefined, 'tool-activity-head');
        head.append(node('strong', tool.name), node('span', tool.state || 'recorded', `state-badge state-${tool.state || 'recorded'}`));
        item.append(head);
        if (tool.arguments_json) item.append(node('p', tool.arguments_json.slice(0, 220), 'tool-activity-args'));
        if (ev?.id && /^[a-f0-9]{64}$/.test(ev.id)) {
          const inspect = node('button', 'Inspect receipt');
          inspect.type = 'button';
          const pre = node('pre', '', 'tool-receipt-pre');
          pre.hidden = true;
          inspect.addEventListener('click', async () => {
            inspect.disabled = true;
            try {
              const receipt = await window.jarvisApp.api(`/api/jobs/${job.id}/evidence/${ev.id}`);
              pre.textContent = JSON.stringify(receipt, null, 2);
              pre.hidden = false;
            } catch (failure) {
              window.jarvisApp.showError(failure.message);
            } finally {
              inspect.disabled = false;
            }
          });
          item.append(inspect, pre);
        }
        activityFrag.append(item);
      }
    }

    countEl.textContent = String(totalItems);
    summaryEl.replaceChildren(approvalFrag);
    if (!activityFrag.childNodes.length) {
      listEl.replaceChildren(node('p', 'No tool activity in this conversation yet.', 'empty'));
    } else {
      listEl.replaceChildren(activityFrag);
    }

    if (!streamingController && !listeningActive) {
      if (currentJob && ['queued', 'running'].includes(currentJob.status)) {
        setOrbState('thinking', 'Working on your request…');
      } else {
        setOrbState(voiceMuted ? 'muted' : 'idle');
      }
    }
  }

  async function streamVoiceAmplitude(signal) {
    try {
      const response = await fetch('/api/voice/amplitude', {signal});
      if (!response.ok || !response.body) return;
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const {done, value} = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, {stream: true});
        const parts = buffer.split(/\r?\n\r?\n/);
        buffer = parts.pop() || '';
        for (const block of parts) {
          parseSseBlock(block, (eventName, payload) => {
            if (eventName === 'amplitude') {
              window.jarvisFace?.setAmplitude?.(payload?.speaking ? Number(payload.amplitude || 0) : 0);
            }
          });
        }
      }
    } catch {}
  }

  async function speakReply(text) {
    if (!text || voiceMuted || !el('voice-speak-toggle')?.checked) return;
    setOrbState('speaking', 'Speaking reply…');
    const ampController = new AbortController();
    const ampTask = voiceAvailable ? streamVoiceAmplitude(ampController.signal) : null;
    try {
      if (voiceAvailable) {
        await window.jarvisApp.api('/api/voice/speak', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({text: text.slice(0, 4000)}),
        });
      } else if ('speechSynthesis' in window) {
        let pulseTimer = null;
        let finishTimer = null;
        await new Promise(resolve => {
          let settled = false;
          const finish = () => {
            if (settled) return;
            settled = true;
            clearInterval(pulseTimer);
            clearTimeout(finishTimer);
            resolve();
          };
          const utterance = new SpeechSynthesisUtterance(text.slice(0, 1200));
          utterance.onboundary = event => {
            const snippet = text.slice(event.charIndex || 0, (event.charIndex || 0) + 6);
            window.jarvisFace?.pulseToken?.(snippet || 'speak');
          };
          utterance.onend = finish;
          utterance.onerror = finish;
          pulseTimer = setInterval(() => {
            window.jarvisFace?.pulseToken?.('speak');
          }, 140);
          finishTimer = setTimeout(finish, 45000);
          window.speechSynthesis.cancel();
          window.speechSynthesis.speak(utterance);
        });
      }
    } catch {} finally {
      ampController.abort();
      window.jarvisFace?.setAmplitude?.(0);
      if (ampTask) await ampTask.catch(() => {});
    }
    if (!streamingController) setOrbState(voiceMuted ? 'muted' : 'idle');
  }

  async function toggleMute() {
    if (!window.jarvisApp?.isAuthenticated()) return;
    if (voiceAvailable) {
      try {
        const data = await window.jarvisApp.api('/api/voice/control', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({action: voiceMuted ? 'unmute' : 'mute'}),
        });
        if (data?.muted) window.jarvisFace?.bargeIn?.();
        applyVoiceStatus(data);
        return;
      } catch {}
    }
    voiceMuted = !voiceMuted;
    if (voiceMuted) {
      window.jarvisFace?.bargeIn?.();
      if ('speechSynthesis' in window) {
        try { window.speechSynthesis.cancel(); } catch {}
      }
    }
    setOrbState(voiceMuted ? 'muted' : 'idle');
  }

  function stopListening() {
    listeningActive = false;
    if (recognition) {
      try { recognition.stop(); } catch {}
      recognition = null;
    }
    setOrbState(voiceMuted ? 'muted' : 'idle');
  }

  async function toggleMic() {
    if (!window.jarvisApp?.isAuthenticated()) return;
    if (orbState === 'speaking' || streamingController) {
      window.jarvisFace?.bargeIn?.();
      if (streamingController) streamingController.abort();
      if (voiceAvailable) {
        try {
          await window.jarvisApp.api('/api/voice/control', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({action: 'barge_in'}),
          });
        } catch {}
      }
      if ('speechSynthesis' in window) {
        try { window.speechSynthesis.cancel(); } catch {}
      }
      setOrbState('idle', 'Interrupted speech.');
      return;
    }
    if (voiceMuted) {
      window.jarvisApp.say('Microphone is muted. Click Unmute first.');
      return;
    }
    if (listeningActive) {
      stopListening();
      return;
    }
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      setOrbState('listening', 'Dictate using Windows dictation (Win+H) or type below; click Mic again to cancel.');
      listeningActive = true;
      el('message')?.focus();
      return;
    }
    listeningActive = true;
    setOrbState('listening', 'Listening… speak now');
    recognition = new SpeechRec();
    recognition.lang = 'en-US';
    recognition.interimResults = true;
    recognition.continuous = false;
    recognition.onresult = event => {
      let transcript = '';
      for (let i = 0; i < event.results.length; i += 1) {
        transcript += event.results[i][0]?.transcript || '';
      }
      const box = el('message');
      if (box && transcript.trim()) {
        box.value = transcript.trim().slice(0, 4000);
        box.dispatchEvent(new Event('input'));
      }
    };
    recognition.onerror = () => {
      listeningActive = false;
      recognition = null;
      setOrbState(voiceMuted ? 'muted' : 'idle', 'Voice mic unavailable — press Win+H for Windows dictation or type below.');
      el('message')?.focus();
    };
    recognition.onend = () => {
      listeningActive = false;
      recognition = null;
      setOrbState(voiceMuted ? 'muted' : 'idle');
    };
    try {
      recognition.start();
    } catch {
      stopListening();
    }
  }

  function parseSseBlock(block, onEvent) {
    let eventName = 'message';
    const dataLines = [];
    for (const rawLine of block.split(/\r?\n/)) {
      if (!rawLine) continue;
      if (rawLine.startsWith('event:')) {
        eventName = rawLine.slice(6).trim();
      } else if (rawLine.startsWith('data:')) {
        dataLines.push(rawLine.slice(5).trimStart());
      }
    }
    if (!dataLines.length) return;
    try {
      onEvent(eventName, JSON.parse(dataLines.join('\n')));
    } catch {}
  }

  async function sendStreamingMessage({message, conversationId, onComplete}) {
    if (!window.jarvisApp?.isAuthenticated() || streamingController) return;
    const sendBtn = el('send');
    const messagesBox = el('messages');
    const controller = new AbortController();
    streamingController = controller;
    if (sendBtn) sendBtn.disabled = true;
    window.jarvisApp.showError('');
    window.jarvisApp.say('Streaming reply…');
    setOrbState('thinking', 'Thinking…');

    const placeholderFrag = document.createDocumentFragment();
    const placeholderSection = node('section', undefined, 'saved-job streaming-live');
    const userArticle = node('article', undefined, 'message user');
    userArticle.append(node('strong', 'You'), node('p', message));
    const assistantArticle = node('article', undefined, 'message assistant streaming');
    const assistantLabel = el('model-provider')?.value === 'ollama' ? 'JARVIS (local)' : 'Dev Agent (offline)';
    const liveParagraph = node('p', '');
    assistantArticle.append(node('strong', assistantLabel), liveParagraph);
    placeholderSection.append(userArticle, assistantArticle);
    placeholderFrag.append(placeholderSection);
    if (messagesBox) {
      const empty = messagesBox.querySelector('.empty');
      if (empty) empty.remove();
      messagesBox.append(placeholderFrag);
      messagesBox.scrollTop = messagesBox.scrollHeight;
    }

    let resolvedConversationId = conversationId || null;
    let accumulated = '';
    let finalReply = '';
    let streamError = '';
    let flushTimer = null;
    let dirtyDom = false;

    const flushTokenDom = () => {
      flushTimer = null;
      if (!dirtyDom) return;
      dirtyDom = false;
      liveParagraph.textContent = accumulated;
      if (messagesBox) messagesBox.scrollTop = messagesBox.scrollHeight;
    };

    const scheduleTokenDomFlush = () => {
      dirtyDom = true;
      if (flushTimer !== null) return;
      flushTimer = setTimeout(flushTokenDom, 33);
    };

    try {
      const response = await fetch('/api/chat/stream', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          message,
          conversation_id: conversationId || null,
          request_id: crypto.randomUUID().replaceAll('-', ''),
        }),
        signal: controller.signal,
      });
      if (!response.ok) {
        let errText = 'Streaming request failed';
        try {
          const errJson = await response.json();
          if (errJson?.error) errText = errJson.error;
        } catch {}
        throw new Error(errText);
      }
      if (!response.body) {
        throw new Error('Streaming response body unavailable');
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const {done, value} = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, {stream: true});
        const parts = buffer.split(/\r?\n\r?\n/);
        buffer = parts.pop() || '';
        for (const block of parts) {
          parseSseBlock(block, (eventName, payload) => {
            if (eventName === 'start') {
              if (payload.conversation_id) resolvedConversationId = payload.conversation_id;
            } else if (eventName === 'token') {
              const delta = String(payload.delta || '');
              if (delta) {
                accumulated += delta;
                setOrbState('speaking', 'Streaming reply…');
                window.jarvisFace?.pulseToken?.(delta);
                scheduleTokenDomFlush();
              }
            } else if (eventName === 'done') {
              if (payload.conversation_id) resolvedConversationId = payload.conversation_id;
              finalReply = String(payload.reply || accumulated || '');
              flushTokenDom();
              assistantArticle.classList.remove('streaming');
            } else if (eventName === 'error') {
              streamError = String(payload.error || 'Streaming failed');
            }
          });
        }
      }
      if (buffer.trim()) {
        parseSseBlock(buffer, (eventName, payload) => {
          if (eventName === 'done') {
            if (payload.conversation_id) resolvedConversationId = payload.conversation_id;
            finalReply = String(payload.reply || accumulated || '');
          } else if (eventName === 'error') {
            streamError = String(payload.error || 'Streaming failed');
          }
        });
      }
      if (streamError) window.jarvisApp.showError(streamError);
    } catch (failure) {
      if (failure?.name !== 'AbortError') {
        window.jarvisApp.showError(failure.message || 'Streaming failed');
      } else {
        window.jarvisApp.say('Streaming cancelled.');
      }
    } finally {
      if (flushTimer !== null) {
        clearTimeout(flushTimer);
        flushTimer = null;
      }
      flushTokenDom();
      streamingController = null;
      if (sendBtn) sendBtn.disabled = false;
    }

    if (onComplete) {
      await onComplete(resolvedConversationId);
    }
    if (/\b(?:remember|forget)\b/i.test(message)) {
      void loadMemorySummary();
    }
    if (finalReply) {
      await speakReply(finalReply);
    } else {
      setOrbState(voiceMuted ? 'muted' : 'idle');
    }
  }

  async function loadMemorySummary() {
    if (!window.jarvisApp?.isAuthenticated()) return;
    const countsEl = el('memory-counts');
    const resultsEl = el('memory-results');
    const statusEl = el('memory-status');
    try {
      const data = await window.jarvisApp.api('/api/memory/summary');
      const counts = data?.counts || {};
      const total = Number(counts.facts || 0) + Number(counts.preferences || 0) + Number(counts.episodes || 0);
      if (countsEl) countsEl.textContent = `${total} items`;
      if (!resultsEl) return;
      const frag = document.createDocumentFragment();
      for (const item of data?.facts || []) {
        frag.append(node('div', `Fact: ${item.content || ''}`, 'drawer-item'));
      }
      for (const item of data?.preferences || []) {
        frag.append(node('div', `Pref ${item.key || ''}: ${item.value || ''}`, 'drawer-item'));
      }
      for (const item of data?.episodes || []) {
        frag.append(node('div', `Episode ${item.title || ''}: ${item.summary || ''}`, 'drawer-item'));
      }
      if (!frag.childNodes.length) {
        resultsEl.replaceChildren(node('p', 'No memories stored yet.', 'empty'));
      } else {
        resultsEl.replaceChildren(frag);
      }
      if (statusEl) statusEl.textContent = 'Memory synchronized.';
    } catch {}
  }

  async function searchMemory(query) {
    if (!window.jarvisApp?.isAuthenticated() || !query) return;
    const resultsEl = el('memory-results');
    const statusEl = el('memory-status');
    try {
      const data = await window.jarvisApp.api('/api/memory/search', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({query}),
      });
      const matches = Array.isArray(data?.matches) ? data.matches : [];
      if (statusEl) statusEl.textContent = `${matches.length} FTS5 match(es).`;
      if (!resultsEl) return;
      const frag = document.createDocumentFragment();
      for (const match of matches) {
        frag.append(node('div', `[${match.kind || 'memory'}] ${match.text || ''}`, 'drawer-item'));
      }
      resultsEl.replaceChildren(frag.childNodes.length ? frag : node('p', 'No matching memories.', 'empty'));
    } catch (failure) {
      if (statusEl) statusEl.textContent = failure.message;
    }
  }

  async function runMemoryBackup() {
    if (!window.jarvisApp?.isAuthenticated()) return;
    const statusEl = el('memory-status');
    if (statusEl) statusEl.textContent = 'Creating memory snapshot…';
    try {
      const data = await window.jarvisApp.api('/api/memory/backup', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({}),
      });
      const mode = data?.encrypted ? 'DPAPI encrypted' : 'local snapshot';
      if (statusEl) {
        statusEl.textContent = `Saved ${mode} (${data?.bytes || 0} B · ${String(data?.sha256 || '').slice(0, 12)}…)`;
      }
    } catch (failure) {
      if (statusEl) statusEl.textContent = failure.message;
    }
  }

  async function loadProactiveSummary() {
    if (!window.jarvisApp?.isAuthenticated()) return;
    const quietEl = el('proactive-quiet-hours');
    const listEl = el('proactive-jobs-list');
    try {
      const data = await window.jarvisApp.api('/api/proactive/summary');
      if (quietEl) quietEl.textContent = `Quiet: ${data?.quiet_hours || 'off'}`;
      if (!listEl) return;
      const frag = document.createDocumentFragment();
      for (const todo of data?.todos || []) {
        frag.append(node('div', `Todo: ${todo.title || ''}`, 'drawer-item'));
      }
      for (const job of data?.jobs || []) {
        frag.append(node('div', `Schedule [${job.kind || 'job'}]: ${job.name || ''}`, 'drawer-item'));
      }
      listEl.replaceChildren(frag.childNodes.length ? frag : node('p', 'No scheduled reminders or jobs yet.', 'empty'));
    } catch {}
  }

  async function triggerMorningBriefing() {
    if (!window.jarvisApp?.isAuthenticated()) return;
    const outEl = el('proactive-briefing-output');
    try {
      const data = await window.jarvisApp.api('/api/proactive/briefing', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({}),
      });
      if (outEl) {
        outEl.textContent = String(data?.summary_text || '');
        outEl.hidden = false;
      }
    } catch (failure) {
      if (outEl) {
        outEl.textContent = failure.message;
        outEl.hidden = false;
      }
    }
  }

  async function loadCopilotStatus() {
    if (!window.jarvisApp?.isAuthenticated()) return;
    const statusEl = el('copilot-status-text');
    const reposEl = el('copilot-repos');
    try {
      const data = await window.jarvisApp.api('/api/copilot/status');
      const repos = Array.isArray(data?.repositories) ? data.repositories : [];
      if (statusEl) {
        statusEl.textContent = `Workers: ${(data?.worker_modes || []).join(' / ')} · Model: ${data?.model_provider || 'mock'}`;
      }
      if (reposEl) {
        const frag = document.createDocumentFragment();
        for (const repo of repos) {
          frag.append(node('div', repo, 'drawer-item'));
        }
        reposEl.replaceChildren(frag.childNodes.length ? frag : node('p', 'No scoped repositories configured.', 'empty'));
      }
    } catch {}
  }

  function selectDrawerTab(tabName) {
    const valid = ['tools', 'memory', 'proactive', 'copilot'].includes(tabName) ? tabName : 'tools';
    for (const btn of document.querySelectorAll('.hud-tab[data-tab]')) {
      const active = btn.dataset.tab === valid;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', String(active));
    }
    for (const name of ['tools', 'memory', 'proactive', 'copilot']) {
      const panel = el(`tab-panel-${name}`);
      if (panel) panel.hidden = name !== valid;
    }
    if (valid === 'memory') void loadMemorySummary();
    if (valid === 'proactive') void loadProactiveSummary();
    if (valid === 'copilot') void loadCopilotStatus();
  }

  function setupQuickCommandsAndDrawer() {
    const toggleBtn = el('hud-drawer-toggle');
    const workspace = el('workspace');
    toggleBtn?.addEventListener('click', () => {
      if (!workspace) return;
      const collapsed = workspace.classList.toggle('drawer-collapsed');
      toggleBtn.setAttribute('aria-expanded', String(!collapsed));
    });

    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && workspace && !workspace.classList.contains('drawer-collapsed')) {
        if (!el('action-review')?.open) {
          workspace.classList.add('drawer-collapsed');
          toggleBtn?.setAttribute('aria-expanded', 'false');
        }
      }
    });

    for (const btn of document.querySelectorAll('.hud-tab[data-tab]')) {
      btn.addEventListener('click', () => selectDrawerTab(btn.dataset.tab || 'tools'));
    }

    for (const btn of document.querySelectorAll('.quick-cmd-btn[data-quick-cmd]')) {
      btn.addEventListener('click', () => {
        const box = el('message');
        const cmd = btn.dataset.quickCmd || '';
        if (!box || !cmd) return;
        box.value = cmd;
        box.dispatchEvent(new Event('input'));
        box.focus();
        if (window.jarvisApp?.isAuthenticated() && !el('send')?.disabled && !streamingController) {
          el('chat-form')?.requestSubmit();
        }
      });
    }

    el('message')?.addEventListener('keydown', event => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        if (el('message')?.value.trim() && !el('send')?.disabled && !streamingController) {
          el('chat-form')?.requestSubmit();
        }
      }
    });

    el('stream-toggle')?.addEventListener('change', event => {
      try {
        sessionStorage.setItem('jarvis-stream-pref', event.target?.checked ? '1' : '0');
      } catch {}
    });

    el('memory-search-form')?.addEventListener('submit', event => {
      event.preventDefault();
      const q = el('memory-search-input')?.value.trim() || '';
      if (q) void searchMemory(q);
      else void loadMemorySummary();
    });
    el('memory-refresh-btn')?.addEventListener('click', () => void loadMemorySummary());
    el('memory-backup-btn')?.addEventListener('click', () => void runMemoryBackup());
    el('proactive-refresh-btn')?.addEventListener('click', () => void loadProactiveSummary());
    el('proactive-briefing-btn')?.addEventListener('click', () => void triggerMorningBriefing());
    el('desktop-autostart-toggle')?.addEventListener('change', event => {
      void setAutostartSetting(Boolean(event.target?.checked));
    });
  }

  function applyAutostartStatus(data) {
    const toggle = el('desktop-autostart-toggle');
    const statusEl = el('desktop-autostart-status');
    if (!data || typeof data !== 'object') return;
    if (toggle) {
      toggle.checked = Boolean(data.enabled);
      toggle.disabled = !data.supported;
    }
    if (statusEl) {
      if (!data.supported) {
        statusEl.textContent = 'Start-with-Windows is available on Windows desktops.';
      } else if (data.enabled) {
        statusEl.textContent = `Enabled in ${data.registry_path || 'HKCU Run'}.`;
      } else {
        statusEl.textContent = 'Off by default (HKCU Run, no admin required).';
      }
    }
  }

  async function loadAutostartSetting() {
    if (!window.jarvisApp?.isAuthenticated()) return;
    try {
      const data = typeof window.pywebview?.api?.get_autostart === 'function'
        ? await window.pywebview.api.get_autostart()
        : await window.jarvisApp.api('/api/settings/autostart');
      applyAutostartStatus(data);
    } catch {}
  }

  async function setAutostartSetting(enabled) {
    const toggle = el('desktop-autostart-toggle');
    const statusEl = el('desktop-autostart-status');
    if (!window.jarvisApp?.isAuthenticated()) return;
    try {
      const data = typeof window.pywebview?.api?.set_autostart === 'function'
        ? await window.pywebview.api.set_autostart(Boolean(enabled))
        : await window.jarvisApp.api('/api/settings/autostart', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({enabled: Boolean(enabled)}),
          });
      applyAutostartStatus(data);
    } catch (failure) {
      if (toggle) toggle.checked = !enabled;
      if (statusEl) statusEl.textContent = failure.message;
    }
  }

  let desktopBridgeBound = false;
  let lastAnimatedJobId = null;
  let initialConversationSeen = false;

  async function attemptDesktopAutoLogin() {
    if (typeof window.pywebview?.api?.get_desktop_token !== 'function') return;
    if (window.jarvisApp?.isAuthenticated()) return;
    try {
      const sessResp = await fetch('/api/session', {signal: AbortSignal.timeout(2000)});
      if (sessResp.ok) return;
    } catch {}
    try {
      const token = await window.pywebview.api.get_desktop_token();
      if (!token) return;
      const resp = await fetch('/api/desktop/auto-login', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({token}),
      });
      if (resp.ok && !sessionStorage.getItem('jarvis-desktop-autologin-reloaded')) {
        sessionStorage.setItem('jarvis-desktop-autologin-reloaded', '1');
        window.location.reload();
      }
    } catch {}
  }

  function setupDesktopBridge() {
    if (typeof window.pywebview?.api?.get_desktop_token !== 'function') return false;
    document.body.classList.add('jarvis-desktop');
    const winControls = el('hud-win-controls');
    if (winControls) winControls.hidden = false;
    if (!desktopBridgeBound) {
      desktopBridgeBound = true;
      const streamToggle = el('stream-toggle');
      let savedStreamPref = null;
      try { savedStreamPref = sessionStorage.getItem('jarvis-stream-pref'); } catch {}
      if (streamToggle) {
        streamToggle.checked = savedStreamPref === null ? true : savedStreamPref === '1';
      }
      const minBtn = el('hud-win-min');
      const maxBtn = el('hud-win-max');
      const closeBtn = el('hud-win-close');
      if (minBtn) minBtn.title = 'Minimize';
      if (maxBtn) maxBtn.title = 'Maximize / Restore';
      if (closeBtn) closeBtn.title = 'Hide to system tray';
      minBtn?.addEventListener('click', () => void window.pywebview?.api?.minimize_window?.());
      maxBtn?.addEventListener('click', () => void window.pywebview?.api?.toggle_maximize?.());
      closeBtn?.addEventListener('click', () => void window.pywebview?.api?.close_to_tray?.());
      document.querySelector('.hud-header')?.addEventListener('dblclick', event => {
        if (event.target?.closest?.('button, select, input, a')) return;
        void window.pywebview?.api?.toggle_maximize?.();
      });
      const desktopCard = el('desktop-autostart-status')?.closest('.drawer-card');
      if (desktopCard && !el('hud-quit-btn')) {
        const quitWrap = node('div', undefined, 'drawer-actions');
        const quitBtn = node('button', 'Quit JARVIS', 'hud-quit-btn');
        quitBtn.id = 'hud-quit-btn';
        quitBtn.type = 'button';
        quitBtn.addEventListener('click', () => void window.pywebview?.api?.quit_app?.());
        quitWrap.append(quitBtn);
        desktopCard.append(quitWrap);
      }
    }
    void attemptDesktopAutoLogin();
    void loadAutostartSetting();
    return true;
  }

  window.addEventListener('pywebviewready', () => {
    setupDesktopBridge();
  });

  if (!setupDesktopBridge()) {
    let bridgeTries = 0;
    const bridgeWaiter = setInterval(() => {
      bridgeTries += 1;
      if (setupDesktopBridge() || bridgeTries >= 32) {
        clearInterval(bridgeWaiter);
      }
    }, 125);
  }

  window.addEventListener('jarvis:boot', event => {
    const detail = event.detail || {};
    setSplashProgress(detail);
    if (detail.ready && Number(detail.percent) >= 100) {
      dismissSplash();
    }
  });

  window.addEventListener('jarvis:auth', event => {
    const authed = Boolean(event.detail?.authenticated);
    document.body.classList.toggle('jarvis-authed', authed);
    if (!authed) {
      dismissSplash(true);
    }
    clearInterval(voicePollTimer);
    voicePollTimer = null;
    if (!authed) {
      if (streamingController) {
        streamingController.abort();
        streamingController = null;
      }
      stopListening();
      toolsLoaded = false;
      voiceAvailable = false;
      voiceMuted = false;
      setOrbState('idle', 'Idle · Voice offline (text ready)');
      el('approval-cards-summary')?.replaceChildren();
      el('tool-activity-list')?.replaceChildren(node('p', 'No tool activity in this conversation yet.', 'empty'));
      el('available-tools-list')?.replaceChildren();
      el('memory-results')?.replaceChildren(node('p', 'No memories stored yet.', 'empty'));
      el('proactive-jobs-list')?.replaceChildren(node('p', 'No scheduled reminders or jobs yet.', 'empty'));
      el('copilot-repos')?.replaceChildren();
      if (el('proactive-briefing-output')) {
        el('proactive-briefing-output').textContent = '';
        el('proactive-briefing-output').hidden = true;
      }
      if (el('memory-counts')) el('memory-counts').textContent = '0 items';
      if (el('tool-activity-count')) el('tool-activity-count').textContent = '0';
      if (el('available-tools-count')) el('available-tools-count').textContent = '0';
      if (el('remote-badge')) el('remote-badge').hidden = true;
      return;
    }
    void refreshVoiceStatus();
    void loadTools();
    void loadRemoteSettings();
    void loadMemorySummary();
    void loadProactiveSummary();
    void loadAutostartSetting();
    void loadCopilotStatus();
    window.requestAnimationFrame(() => {
      window.jarvisFace?.resume?.();
      window.jarvisFace?.renderStaticFrame?.();
    });
    voicePollTimer = setInterval(() => void refreshVoiceStatus(), 5000);
  });

  window.addEventListener('jarvis:conversation', event => {
    const conv = event.detail?.conversation || null;
    const job = event.detail?.currentJob || null;
    renderToolActivity(conv, job);
    if (!job?.id) {
      initialConversationSeen = true;
      return;
    }
    if (!initialConversationSeen) {
      initialConversationSeen = true;
      lastAnimatedJobId = job.id;
      return;
    }
    if (job.status === 'completed' && job.id !== lastAnimatedJobId) {
      lastAnimatedJobId = job.id;
      const answerText = job.snapshot?.answer?.text || '';
      if (!streamingController && answerText) {
        if (el('voice-speak-toggle')?.checked && !voiceMuted) {
          void speakReply(answerText);
        } else if (!voiceMuted) {
          setOrbState('speaking', 'Reply ready');
          window.jarvisFace?.pulseToken?.(answerText.slice(0, 12));
          setTimeout(() => {
            if (!streamingController && !listeningActive) {
              setOrbState(voiceMuted ? 'muted' : 'idle');
            }
          }, 900);
        }
      }
      const lastUser = (job.snapshot?.messages || []).findLast?.(m => m.role === 'user')?.content || '';
      if (/\b(?:remember|forget)\b/i.test(lastUser)) {
        void loadMemorySummary();
      }
    }
  });

  el('mic-btn')?.addEventListener('click', () => void toggleMic());
  el('voice-mute-btn')?.addEventListener('click', () => void toggleMute());
  setupQuickCommandsAndDrawer();

  window.jarvisUI = {
    shouldStream: () => Boolean(el('stream-toggle')?.checked),
    sendStreamingMessage,
    setOrbState,
    refreshVoiceStatus,
    selectDrawerTab,
    splash: {
      getState: () => el('jarvis-splash')?.dataset.state || 'done',
      setSplashProgress,
      dismiss: dismissSplash,
    },
  };

  void runBootSequence();
})();
