/* Explicit funded text jobs. Refresh/reconnect never resubmit inference. */
(() => {
  const item = id => document.getElementById(id);
  const key = 'personal-dev-agent-live-v1';
  let saved = {};
  try { saved = JSON.parse(sessionStorage.getItem(key) || '{}') || {}; } catch {}
  let job = /^[a-f0-9]{64}$/.test(saved.job || '') ? saved.job : null;
  let request = /^[a-f0-9]{32}$/.test(saved.request || '') ? saved.request : null;
  let busy = false;
  let running = false;
  let renderedMessages = '';
  let renderedHistory = '';
  let timer;
  function persist() { try { sessionStorage.setItem(key, JSON.stringify({job, request})); } catch {} }
  async function api(path, options = {}) {
    const send = window.hostedAuth ? window.hostedAuth.request : fetch;
    const response = await send(path, {...options, signal: AbortSignal.timeout(8000)});
    const body = await response.json();
    if (!response.ok) throw new Error(response.status === 404 ? 'Saved live job not found.' :
      response.status === 401 ? 'Log in to read live state.' : 'Live request unavailable. Refresh saved state before retrying.');
    return body;
  }
  function render(value) {
    job = value.id; persist();
    running = ['queued', 'running'].includes(value.status);
    const status = `Saved live job: ${value.status}. Usage reserved or measured: ${value.usage.reserved_or_measured_units} units. Budget charge: USD ${(value.usage.reserved_or_measured_microusd / 1000000).toFixed(6)}.`;
    if (item('live-status').textContent !== status) item('live-status').textContent = status;
    item('live-cancel').hidden = !value.cancellable;
    item('live-send').disabled = busy || running;
    item('live-evidence-panel').hidden = !value.snapshot.github;
    item('live-evidence').textContent = value.snapshot.github ? JSON.stringify(value.snapshot.github, null, 2) : '';
    const signature = JSON.stringify(value.snapshot.messages);
    if (signature !== renderedMessages) {
      renderedMessages = signature;
      item('live-result').replaceChildren();
      for (const message of value.snapshot.messages) {
      const paragraph = document.createElement('p');
      paragraph.textContent = `${message.role === 'assistant' ? 'Advisory model response' : 'You'}: ${message.content}`;
      item('live-result').append(paragraph);
      }
    }
    if (running) timer = setTimeout(refresh, 1500);
  }
  async function refresh() {
    clearTimeout(timer);
    try {
      if (job) render(await api(`/api/live/jobs/${job}`));
      else if (request) render(await api(`/api/live/requests/${request}`));
      const history = await api('/api/live/jobs');
      const signature = JSON.stringify(history.jobs);
      if (signature !== renderedHistory) {
        renderedHistory = signature;
        item('live-history').replaceChildren();
        for (const value of history.jobs) {
        const button = document.createElement('button'); button.type = 'button';
        button.textContent = `${value.title} · ${value.status}`;
        button.addEventListener('click', () => { job = value.id; request = null; persist(); void refresh(); });
        item('live-history').append(button);
        }
      }
      if (history.more_available) item('live-status').textContent += ' History is limited to 100 records; saved request IDs remain valid.';
    } catch (error) { item('live-status').textContent = error.message; }
  }
  item('live-form').addEventListener('submit', async event => {
    event.preventDefault(); if (busy) return;
    busy = true; item('live-send').disabled = true;
    if (!request || job) { request = crypto.randomUUID().replaceAll('-', ''); job = null; }
    persist();
    item('live-status').textContent = 'Saving the funded live request…';
    try {
      const payload = {message: item('live-message').value, request_id: request};
      if (item('live-github').checked) {
        payload.github = {repository: 'Dileesha001/personal-dev-agent-sandbox',
          revision: item('live-revision').value, path: item('live-path').value};
        if (item('live-issue').value) payload.github.issue = Number(item('live-issue').value);
        if (item('live-pr').value) payload.github.pull_request = Number(item('live-pr').value);
      }
      render(await api('/api/live/jobs', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)}));
    } catch (error) { item('live-status').textContent = error.message; }
    finally { busy = false; item('live-send').disabled = running; }
  });
  item('live-refresh').addEventListener('click', () => void refresh());
  item('live-github').addEventListener('change', () => {
    for (const id of ['live-revision', 'live-path', 'live-issue', 'live-pr']) item(id).disabled = !item('live-github').checked;
    item('live-revision').required = item('live-github').checked;
    item('live-path').required = item('live-github').checked;
  });
  item('live-cancel').addEventListener('click', async () => {
    if (!job) return;
    try { render(await api(`/api/live/jobs/${job}/cancel`, {method: 'POST'})); }
    catch (error) { item('live-status').textContent = error.message; }
  });
  item('live-panel').addEventListener('toggle', () => { if (item('live-panel').open) void refresh(); });
})();
