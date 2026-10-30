'use strict';
const status = document.getElementById('status');
const login = document.getElementById('login');
const logout = document.getElementById('logout');
login.addEventListener('click', async () => {
  login.disabled = true;
  try { await window.hostedAuth.login(); }
  catch { status.textContent = 'Login could not start. Reload this page and try again.'; login.disabled = false; }
});
logout.addEventListener('click', async () => {
  logout.disabled = true;
  try { await window.hostedAuth.logout(); }
  catch { status.textContent = 'Logout could not be confirmed. Try again.'; logout.disabled = false; }
});
window.hostedAuth.request('/api/session').then(async response => {
  if (response.ok && (await response.json()).authenticated === true) {
    status.textContent = 'Owner identity verified. Your hosted session is active.';
    login.hidden = true;
    logout.hidden = false;
  } else status.textContent = response.status === 403 ? 'This identity is not the configured owner.' : 'Log in to verify owner access.';
}).catch(() => { status.textContent = 'Session check failed. Reload this page and try again.'; });
