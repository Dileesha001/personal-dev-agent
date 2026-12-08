/* Server state is authoritative. Reconnect reads never submit a new job. */
const el = id => document.getElementById(id);
const active = job => job && ['queued', 'running'].includes(job.status);
const storageKey = 'personal-dev-agent-tab-v1';
let saved = {};
try { saved = JSON.parse(sessionStorage.getItem(storageKey) || '{}') || {}; } catch {}
let selected = /^[a-f0-9]{32}$/.test(saved.selected || '') ? saved.selected : null;
let pending = saved.pending;
if (!pending || typeof pending.message !== 'string' || !/^[A-Za-z0-9_-]{1,80}$/.test(pending.request_id || '') ||
    (pending.conversation_id !== null && !/^[a-f0-9]{32}$/.test(pending.conversation_id || ''))) pending = null;
let authenticated = false;
let epoch = 0;
let refreshVersion = 0;
let timer;
let submitting = false;
let savingModel = false;
let modelSettings = {model_provider: 'mock', model_name: 'offline-mock', ollama_model: ''};
let currentJob = null;
let newChat = false;
let renderedMessages = '';
let renderedList = '';
const stale = Symbol('stale session');
el('message').value = typeof saved.draft === 'string' ? saved.draft.slice(0, 4000) : '';

function persist() {
  try { sessionStorage.setItem(storageKey, JSON.stringify({selected, pending, draft: el('message').value})); } catch {}
}
function say(text) { if (el('status').textContent !== text) el('status').textContent = text; }
function showError(text = '') { el('error').textContent = text; el('error').hidden = !text; }
function applyModelSettings(data) {
  if (!data || typeof data.model_provider !== 'string') return;
  modelSettings = data;
  const select = el('model-provider');
  if (select) {
    select.value = data.model_provider;
    const ollamaOption = select.querySelector('option[value="ollama"]');
    if (ollamaOption) {
      ollamaOption.textContent = data.ollama_model ? `Local Ollama (${data.ollama_model})` : 'Local Ollama';
    }
  }
  const badge = document.querySelector('header .badge');
  if (badge) {
    badge.textContent = data.model_provider === 'ollama' ? `Local Ollama · ${data.model_name}` : 'Mock chat by default';
  }
}
async function loadModelSettings(version) {
  try {
    const data = await api('/api/settings/model', {}, version);
    if (version !== epoch) return;
    applyModelSettings(data);
  } catch (failure) {
    if (failure === stale) throw failure;
  }
}
function controls() {
  el('send').disabled = !authenticated || submitting || !!pending || active(currentJob);
  el('retry').hidden = !authenticated || !pending || !!pending.job_id;
  el('retry').disabled = submitting;
  el('new-conversation').disabled = submitting;
  if (el('model-provider')) {
    el('model-provider').disabled = !authenticated || submitting || savingModel || !!pending || active(currentJob);
  }
}
function authState(value) {
  closeReview();
  authenticated = value;
  epoch += 1;
  refreshVersion += 1;
  clearTimeout(timer);
  el('owner-secret').hidden = value || !!window.hostedAuth;
  el('owner-secret').required = !value && !window.hostedAuth;
  document.querySelector('label[for="owner-secret"]').hidden = value || !!window.hostedAuth;
  el('login').hidden = value;
  el('logout').hidden = !value;
  el('workspace').hidden = !value;
  el('auth-status').textContent = value ? 'Owner session active. Jobs and messages are saved on the server.' :
    'Log in to open your saved conversations. Your unsent draft is preserved in this tab.';
  renderedMessages = renderedList = '';
  currentJob = null;
  el('messages').replaceChildren();
  el('conversations').replaceChildren();
  el('conversation-title').textContent = 'New conversation';
  el('job-status').textContent = '';
  showError();
  el('job-progress').hidden = true;
  if (!value) applyModelSettings({model_provider: 'mock', model_name: 'offline-mock', ollama_model: ''});
  window.dispatchEvent(new CustomEvent('jarvis:auth', {detail: {authenticated: value}}));
  controls();
}
async function api(path, options = {}, version = epoch) {
  const request = window.hostedAuth ? window.hostedAuth.request : fetch;
  const response = await request(path, {...options, signal: AbortSignal.timeout(8000)});
  const data = await response.json();
  if (version !== epoch) throw stale;
  if (response.status === 401) {
    authState(false);
    el('owner-secret').focus();
    el('auth-status').textContent = 'Your session expired. Log in to reconnect; your unsent draft is preserved.';
    throw new Error('Your session expired. Log in to reconnect to saved state.');
  }
  if (!response.ok) {
    const failure = new Error(data.error || 'Request failed');
    failure.status = response.status;
    throw failure;
  }
  return data;
}
function node(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}
function drawHistory(list) {
  const signature = JSON.stringify([selected, list]);
  if (signature === renderedList) return;
  renderedList = signature;
  el('history-empty').hidden = list.length > 0;
  const fragment = document.createDocumentFragment();
  for (const conversation of list) {
    const button = node('button', undefined);
    button.type = 'button';
    button.dataset.conversationId = conversation.id;
    button.setAttribute('aria-current', String(conversation.id === selected));
    button.append(node('span', conversation.title));
    const date = node('time', new Date(conversation.updated_at).toLocaleString());
    date.dateTime = conversation.updated_at;
    button.append(date);
    button.addEventListener('click', () => {
      if (pending) pending.follow = false;
      selected = conversation.id;
      newChat = false;
      renderedMessages = '';
      persist();
      void refresh();
    });
    fragment.append(button);
  }
  el('conversations').replaceChildren(fragment);
}
function drawConversation(conversation) {
  const jobs = conversation?.jobs || [];
  currentJob = jobs.at(-1) || null;
  el('conversation-title').textContent = conversation?.title || 'New conversation';
  el('job-progress').hidden = !currentJob;
  if (currentJob) {
    const requested = currentJob.snapshot.cancellation_requested;
    const progress = `${currentJob.status.replaceAll('_', ' ')}${requested && active(currentJob) ? ' · cancellation requested' : ''}`;
    const modeLabel = currentJob.snapshot.mode === 'local' ? 'local' : 'offline';
    el('job-status').textContent = `Job ${progress} · ${modeLabel}`;
    el('job-running').hidden = !active(currentJob);
    el('cancel-job').hidden = !active(currentJob);
    el('cancel-job').disabled = !!requested;
  }
  const signature = JSON.stringify(jobs);
  if (signature === renderedMessages) {
    window.dispatchEvent(new CustomEvent('jarvis:conversation', {detail: {conversation, currentJob}}));
    controls();
    return;
  }
  renderedMessages = signature;
  const opened = new Set([...el('messages').querySelectorAll('details[open]')].map(item => item.dataset.job));
  const nearBottom = el('messages').scrollHeight - el('messages').scrollTop - el('messages').clientHeight < 80;
  const fragment = document.createDocumentFragment();
  if (!jobs.length) fragment.append(node('p', 'Start a conversation. Messages and job progress will be saved here.', 'empty'));
  for (const job of jobs) {
    const section = node('section', undefined, 'saved-job');
    section.dataset.jobId = job.id;
    const snapshot = job.snapshot;
    const assistantLabel = snapshot.mode === 'local' ? 'JARVIS (local)' : 'Dev Agent (offline)';
    for (const message of snapshot.messages || []) {
      if (!['user', 'assistant'].includes(message.role) || !message.content) continue;
      const article = node('article', undefined, `message ${message.role}`);
      article.append(node('strong', message.role === 'user' ? 'You' : assistantLabel), node('p', message.content));
      section.append(article);
    }
    section.append(node('p', `Job ${job.status.replaceAll('_', ' ')} · ${snapshot.iterations || 0} model steps · ${snapshot.tool_calls || 0} tool attempts · ${snapshot.accounted_tokens || 0} accounted tokens`, 'job-meta'));
    for (const approval of job.approvals || []) {
      const card = node('div', undefined, `approval-card status-${approval.status}`);
      const header = node('div', undefined, 'approval-card-header');
      header.append(node('strong', 'Pending owner approval'), node('span', approval.status, 'approval-status-pill'));
      card.append(header);
      if (approval.expires_at) {
        card.append(node('p', `Expires ${new Date(approval.expires_at).toLocaleString()}`, 'approval-card-meta'));
      }
      const review = node('button', `Review action · ${approval.status}`);
      review.type = 'button';
      review.dataset.approvalId = approval.id;
      review.addEventListener('click', () => void openReview(approval.id));
      card.append(review);
      section.append(card);
    }
    if (job.report.stop_reason) section.append(node('p', `Stopped: ${job.report.stop_reason}`, 'job-meta'));
    const details = node('details');
    details.dataset.job = job.id;
    details.open = opened.has(job.id);
    details.append(node('summary', `Job evidence (${job.report.evidence.length})`));
    details.append(node('p', 'Offline simulation. No real external work is verified.'));
    const counts = ['simulated', 'proposed', 'failed', 'blocked', 'uncertain'].map(name => `${name}: ${(job.report[name] || []).length}`).join(' · ');
    details.append(node('p', counts, 'job-meta'));
    if (!job.report.evidence.length) details.append(node('p', 'No tool receipts. This job used the offline model only.'));
    const receipts = node('div', undefined, 'evidence-list');
    for (const evidence of job.report.evidence) {
      if (!/^[a-f0-9]{64}$/.test(evidence.id)) continue;
      const button = node('button', `Inspect ${evidence.kind.replaceAll('_', ' ')} · ${evidence.dispatch_state || 'simulation'}`);
      button.type = 'button';
      const output = node('pre');
      output.tabIndex = 0;
      output.setAttribute('aria-label', 'Saved tool receipt');
      output.hidden = true;
      button.addEventListener('click', async () => {
        button.disabled = true;
        try {
          const receipt = await api(`/api/jobs/${job.id}/evidence/${evidence.id}`);
          output.textContent = JSON.stringify(receipt, null, 2);
          output.hidden = false;
        } catch (failure) { if (failure !== stale) showError(failure.message); }
        finally { button.disabled = false; }
      });
      receipts.append(button, output);
    }
    details.append(receipts);
    section.append(details);
    fragment.append(section);
  }
  el('messages').replaceChildren(fragment);
  if (nearBottom) el('messages').scrollTop = el('messages').scrollHeight;
  window.dispatchEvent(new CustomEvent('jarvis:conversation', {detail: {conversation, currentJob}}));
  controls();
}
async function recoverPending(version) {
  if (!pending) return;
  const submission = pending;
  try {
    const job = await api(`/api/requests/${submission.request_id}`, {}, version);
    if (pending !== submission) return;
    submission.job_id = job.id;
    if (submission.follow !== false) {
      selected = job.conversation_id;
      newChat = false;
      submission.follow = false;
    }
    if (!active(job)) {
      pending = null;
      if (el('message').value.trim() === submission.message) el('message').value = '';
    }
    persist();
  } catch (failure) {
    if (failure.status !== 404) throw failure;
    if (submission.job_id) {
      pending = null;
      if (!el('message').value) el('message').value = submission.message;
      persist();
      return;
    }
    say('Submission outcome is unknown. Refresh saved state or retry the same saved message.');
  }
}
async function refresh() {
  if (!authenticated) return;
  clearTimeout(timer);
  const version = epoch;
  const view = ++refreshVersion;
  try {
    await loadModelSettings(version);
    await recoverPending(version);
    const list = await api('/api/conversations', {}, version);
    if (view !== refreshVersion) return;
    if (!selected && !newChat && list.length) selected = list[0].id;
    let conversation = null;
    if (selected) {
      try { conversation = await api(`/api/conversations/${selected}`, {}, version); }
      catch (failure) {
        if (failure.status !== 404) throw failure;
        selected = null;
      }
    }
    if (view !== refreshVersion) return;
    drawHistory(list);
    drawConversation(conversation);
    persist();
    if (pending && !pending.job_id) say('Submission outcome is unknown. Retry uses the same saved message and request ID.');
    else if (active(currentJob)) say('Following saved job progress. Refreshing does not submit another job.');
    else if (pending) say('A job is active in another conversation. Its saved state is being checked.');
    else say(currentJob ? `Saved job ${currentJob.status.replaceAll('_', ' ')}. You can send another message.` : 'Messages and jobs are saved on the server.');
    showError();
  } catch (failure) {
    if (failure !== stale) showError(`${failure.message} Use Refresh saved state to reconnect; no message was resubmitted.`);
  } finally {
    if (version === epoch && authenticated && view === refreshVersion) {
      controls();
      timer = setTimeout(refresh, active(currentJob) || pending ? 1200 : 10000);
    }
  }
}
async function submitPending() {
  if (!authenticated || !pending || submitting) return;
  const submission = pending;
  const version = epoch;
  submitting = true;
  controls();
  say('Saving your job…');
  showError();
  try {
    const response = await api('/api/jobs', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: submission.message, request_id: submission.request_id, conversation_id: submission.conversation_id})}, version);
    submission.job_id = response.job_id;
    if (submission.follow !== false) {
      selected = response.conversation_id;
      newChat = false;
      submission.follow = false;
    }
    if (el('message').value.trim() === submission.message) el('message').value = '';
    persist();
    await refresh();
  } catch (failure) {
    if (failure !== stale) showError(`${failure.message} Your message is preserved. Refresh saved state first; Retry saved message keeps the same request ID.`);
    if (version === epoch && authenticated) void refresh();
  } finally {
    if (version === epoch) { submitting = false; controls(); }
  }
}
el('message').addEventListener('input', persist);
el('chat-form').addEventListener('submit', event => {
  event.preventDefault();
  const message = el('message').value.trim();
  if (!message || el('send').disabled) return;
  if (window.jarvisUI && window.jarvisUI.shouldStream()) {
    el('message').value = '';
    persist();
    void window.jarvisUI.sendStreamingMessage({
      message,
      conversationId: selected,
      onComplete: convId => {
        if (convId) {
          selected = convId;
          newChat = false;
          persist();
        }
        return refresh();
      },
    });
    return;
  }
  pending = {message, request_id: crypto.randomUUID().replaceAll('-', ''), conversation_id: selected, follow: true};
  persist();
  void submitPending();
});
el('retry').addEventListener('click', () => void submitPending());
el('refresh').addEventListener('click', () => void refresh());
if (el('model-provider')) {
  el('model-provider').addEventListener('change', async () => {
    if (!authenticated || savingModel) return;
    const select = el('model-provider');
    const prevProvider = modelSettings.model_provider || 'mock';
    const nextProvider = select.value;
    savingModel = true;
    controls();
    showError();
    try {
      const updated = await api('/api/settings/model', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({model_provider: nextProvider}),
      });
      applyModelSettings(updated);
      say(`Model set to ${updated.model_provider === 'ollama' ? `Local Ollama (${updated.model_name})` : 'Offline mock'}.`);
    } catch (failure) {
      if (failure !== stale) {
        select.value = prevProvider;
        showError(failure.message);
      }
    } finally {
      savingModel = false;
      controls();
    }
  });
}
el('new-conversation').addEventListener('click', () => {
  if (pending) pending.follow = false;
  selected = null;
  newChat = true;
  drawConversation(null);
  persist();
  void refresh();
  el('message').focus();
});
el('cancel-job').addEventListener('click', async () => {
  if (!currentJob || !active(currentJob)) return;
  el('cancel-job').disabled = true;
  try {
    await api(`/api/jobs/${currentJob.id}/cancel`, {method: 'POST'});
    say('Cancellation requested. Waiting for the saved job to stop.');
    await refresh();
  } catch (failure) {
    if (failure !== stale) showError(failure.message);
    el('cancel-job').disabled = false;
  }
});
el('login-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (window.hostedAuth) {
    try { await window.hostedAuth.login(); }
    catch (failure) { el('auth-status').textContent = failure.message; }
    return;
  }
  const secret = el('owner-secret').value;
  el('owner-secret').value = '';
  el('login').disabled = true;
  try {
    const response = await fetch('/api/login', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({secret}), signal: AbortSignal.timeout(8000)});
    if (!response.ok) throw new Error('Login failed or rate limited. Check your secret and retry in a minute.');
    authState(true);
    submitting = false;
    await refresh();
    el('message').focus({preventScroll: true});
  } catch (failure) { el('auth-status').textContent = failure.message; }
  finally { el('login').disabled = false; }
});
el('logout').addEventListener('click', async () => {
  try {
    if (window.hostedAuth) { await window.hostedAuth.logout(); return; }
    await api('/api/logout', {method: 'POST'});
    pending = selected = null;
    el('message').value = '';
    persist();
    authState(false);
    el('owner-secret').focus();
  } catch (failure) { if (failure !== stale) el('auth-status').textContent = failure.message; }
});
window.addEventListener('online', () => void refresh());
window.addEventListener('focus', () => void refresh());
document.addEventListener('visibilitychange', () => { if (!document.hidden) void refresh(); });
let reviewedAction = null;
let reviewBusy = false;
let reviewGeneration = 0;
let reviewSource = null;
function closeReview() {
  reviewGeneration += 1;
  reviewedAction = null;
  if (el('action-review').open) el('action-review').close();
  if (reviewSource && authenticated) {
    const source = [...document.querySelectorAll('[data-approval-id]')].find(item => item.dataset.approvalId === reviewSource);
    (source || el('message')).focus();
  }
  reviewSource = null;
  el('review-content').replaceChildren();
  el('review-status').textContent = '';
  el('review-error').textContent = '';
}
function reviewControls() {
  const r = reviewedAction;
  const available = r && r.job_status === 'approval_required' && Date.parse(r.expires_at) > Date.now();
  for (const [id, statuses] of [['approve-action', ['pending']], ['reject-action', ['pending']],
    ['revoke-action', ['pending', 'approved']], ['resume-action', ['approved']]]) {
    el(id).disabled = reviewBusy || !available || !statuses.includes(r?.status) ||
      (['approve-action', 'resume-action'].includes(id) && !r?.plan.reviewable);
  }
  el('action-review').setAttribute('aria-busy', String(reviewBusy));
}
function drawReview(r) {
  reviewedAction = r;
  el('review-status').textContent = `${r.status} · Plan version ${r.plan_version} · Expires ${new Date(r.expires_at).toLocaleString()}`;
  const content = el('review-content');
  content.replaceChildren(node('p', r.effects));
  content.append(node('h3', 'Exact proposed targets and arguments'));
  for (const step of r.plan.steps) {
    content.append(node('h4', step.name));
    const pre = node('pre', JSON.stringify(JSON.parse(step.arguments_json), null, 2));
    pre.tabIndex = 0;
    pre.setAttribute('aria-label', 'Exact action arguments');
    content.append(pre);
  }
  content.append(node('h3', 'File changes and validation'));
  content.append(node('p', 'No file patch or worker checks are attached to this simulated proposal. Approval validates the stored tool arguments and produces a simulated receipt; it does not verify a code change.'));
  content.append(node('p', r.plan.reviewable ? 'Stored plan is reviewable. Scope, arguments, expiry and remaining execution limits are checked again by the server before dispatch.' : 'This plan is redacted or cannot be reviewed. Create a new proposal.'));
  const binding = node('pre', `Plan SHA-256: ${r.plan_digest}\n${JSON.stringify(r.plan.scope, null, 2)}`);
  binding.tabIndex = 0;
  binding.setAttribute('aria-label', 'Plan binding and execution scope');
  content.append(binding, node('h3', 'Decision history'));
  content.append(node('p', r.events.map(event => `${event.decision} · ${new Date(event.created_at).toLocaleString()}`).join('\n') || 'No decisions yet.'));
  reviewControls();
}
async function openReview(id) {
  closeReview();
  reviewSource = id;
  const generation = reviewGeneration;
  reviewBusy = true;
  el('review-status').textContent = 'Loading the saved action…';
  reviewControls();
  el('action-review').showModal();
  el('review-title').focus();
  try {
    const r = await api(`/api/approvals/${id}`);
    if (generation === reviewGeneration) drawReview(r);
  } catch (failure) {
    if (failure !== stale && generation === reviewGeneration) el('review-error').textContent = failure.message;
  } finally {
    if (generation === reviewGeneration) { reviewBusy = false; reviewControls(); }
  }
}
async function decideAction(decision) {
  if (!reviewedAction || reviewBusy) return;
  const r = reviewedAction;
  const generation = reviewGeneration;
  reviewBusy = true;
  reviewControls();
  el('review-error').textContent = '';
  el('review-status').textContent = 'Saving action…';
  try {
    const resume = decision === 'resume';
    await api(`/api/approvals/${r.id}/${resume ? 'resume' : 'decision'}`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({digest: r.plan_digest, version: r.plan_version, ...(resume ? {} : {decision})})});
    const updated = await api(`/api/approvals/${r.id}`);
    if (generation === reviewGeneration) drawReview(updated);
    await refresh();
  } catch (failure) {
    if (failure !== stale && generation === reviewGeneration) {
      el('review-error').textContent = `${failure.message} Close and reopen this review to read saved state before another action.`;
      reviewedAction = null;
    }
  } finally {
    if (generation === reviewGeneration) { reviewBusy = false; reviewControls(); }
  }
}
for (const [id, decision] of [['approve-action', 'approved'], ['reject-action', 'rejected'],
  ['revoke-action', 'revoked'], ['resume-action', 'resume']]) {
  el(id).addEventListener('click', () => void decideAction(decision));
}
el('close-review').addEventListener('click', closeReview);
el('action-review').addEventListener('cancel', event => { event.preventDefault(); closeReview(); });
setInterval(() => { if (el('action-review').open) reviewControls(); }, 1000);

window.jarvisApp = {
  api,
  refresh,
  openReview,
  say,
  showError,
  getSelected: () => selected,
  setSelected: id => { selected = id; newChat = false; persist(); },
  isAuthenticated: () => authenticated,
};


authState(false);

const initialEpoch = epoch;

(window.hostedAuth ? window.hostedAuth.request : fetch)('/api/session', {signal: AbortSignal.timeout(8000)}).then(response => {

  if (epoch !== initialEpoch) return;

  if (response.ok) { authState(true); void refresh(); }

}).catch(() => {});
