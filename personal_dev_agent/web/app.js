const form = document.querySelector('#chat-form');
const input = document.querySelector('#message');
const messages = document.querySelector('#messages');
const send = document.querySelector('#send');
const status = document.querySelector('#status');
function append(name, text, className) {
  const article = document.createElement('article');
  article.className = className;
  const label = document.createElement('strong');
  label.textContent = name;
  const body = document.createElement('p');
  body.textContent = text;
  article.append(label, body);
  messages.append(article);
  article.scrollIntoView({block: 'nearest'});
}
document.querySelectorAll('[data-prompt]').forEach(button => {
  button.addEventListener('click', () => { input.value = button.dataset.prompt; input.focus(); });
});
form.addEventListener('submit', async event => {
  event.preventDefault();
  const message = input.value.trim();
  if (!message || send.disabled) return;
  append('You', message, 'user');
  send.disabled = true;
  status.textContent = 'Waiting for the local agent…';
  try {
    const response = await fetch('/api/chat', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({message}), signal: AbortSignal.timeout(15000)});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Request failed');
    append('Dev Agent', data.reply, 'assistant');
    input.value = '';
    status.textContent = 'Offline reply received. No tasks were executed.';
  } catch (error) {
    status.textContent = `Could not send: ${error.message}. Your draft is preserved.`;
  } finally { send.disabled = false; input.focus(); }
});
