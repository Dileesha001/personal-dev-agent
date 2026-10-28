// Explicit real Chrome test; Node 24 built-ins only. No package install required.
import {spawn} from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import assert from 'node:assert/strict';

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const root = process.cwd();
const profile = await fs.mkdtemp(path.join(os.tmpdir(), 'agent-t25-chrome-'));
let browser;
let socket;
let nextId = 0;
const calls = new Map();
const fixture = spawn(path.join(root, '.venv/Scripts/python.exe'), ['-m', 'tests.integration.browser_fixture'], {cwd: root, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe']});
let stderr = '';
fixture.stderr.on('data', data => { stderr += data; });
async function ready() {
  let buffer = '';
  return await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Browser fixture startup timeout')), 15000);
    fixture.stdout.on('data', data => {
      buffer += data;
      const end = buffer.indexOf('\n');
      if (end < 0) return;
      clearTimeout(timeout);
      try { resolve(JSON.parse(buffer.slice(0, end))); } catch (failure) { reject(failure); }
    });
    fixture.on('exit', code => { clearTimeout(timeout); reject(new Error(`Fixture exited ${code}: ${stderr}`)); });
  });
}
let session;
let stopFile;
function cdp(method, params = {}, useSession = true) {
  return new Promise((resolve, reject) => {
    const id = ++nextId;
    const timeout = setTimeout(() => { calls.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 15000);
    calls.set(id, {resolve, reject, timeout});
    socket.send(JSON.stringify({id, method, params, ...(useSession && session ? {sessionId: session} : {})}));
  });
}
async function evaluate(expression) {
  const result = await cdp('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
  if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
  return result.result.value;
}
async function until(expression, label) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    if (await evaluate(`(()=>{try{return (${expression});}catch{return false;}})()`)) return;
    await wait(100);
  }
  const state = await evaluate("document.body.innerText.slice(-1800)");
  const debug = await evaluate("JSON.stringify({pending, currentStatus:currentJob?.status, epoch, refreshVersion})");
  throw new Error(`Browser assertion timed out: ${label}\n${state}\n${debug}\nFixture: ${stderr}`);
}
try {
  const fixtureInfo = await ready();
  const {origin} = fixtureInfo;
  stopFile = fixtureInfo.stop_file;
  browser = spawn('C:/Program Files/Google/Chrome/Application/chrome.exe', ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'], {windowsHide: true, stdio: 'ignore'});
  let port;
  for (let n = 0; n < 150; n++) {
    try { port = Number((await fs.readFile(path.join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0]); break; } catch { await wait(100); }
  }
  assert.ok(port, 'Chrome DevTools did not start');
  const version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
  socket = new WebSocket(version.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, {once:true}); socket.addEventListener('error', reject, {once:true}); });
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (!calls.has(message.id)) return;
    const call = calls.get(message.id);
    calls.delete(message.id);
    clearTimeout(call.timeout);
    if (message.error) call.reject(new Error(JSON.stringify(message.error))); else call.resolve(message.result);
  });
  const target = await cdp('Target.createTarget', {url: 'about:blank'}, false);
  session = (await cdp('Target.attachToTarget', {targetId: target.targetId, flatten: true}, false)).sessionId;
  await cdp('Page.enable');
  await cdp('Runtime.enable');
  await cdp('Emulation.setDeviceMetricsOverride', {width: 1360, height: 1000, deviceScaleFactor: 1, mobile: false});
  await cdp('Page.navigate', {url: origin});
  await until("document.readyState === 'complete' && typeof authState === 'function'", 'login form');
  await evaluate("document.getElementById('owner-secret').value='browser-integration-secret-'.repeat(3); document.getElementById('login-form').requestSubmit();");
  await until("!document.getElementById('workspace').hidden && document.querySelectorAll('#conversations button').length === 2", 'saved history after login');
  await evaluate("document.querySelectorAll('#conversations button')[1].click()");
  await until("document.querySelectorAll('#messages .saved-job').length === 1 && !document.querySelector('[data-approval-id]') && document.getElementById('conversation-title').textContent.includes('<img')", 'restored saved messages');
  assert.equal(await evaluate('window.injected === true'), false, 'Saved messages must render as text');
  await evaluate("document.querySelector('#messages details').open=true; document.querySelector('#messages .evidence-list button').click();");
  await until("!!document.querySelector('#messages pre:not([hidden])')", 'tool receipt');
  assert.ok((await evaluate("document.querySelector('#messages pre').textContent")).includes('simulation'));
  await fs.mkdir(path.join(root, '.setup-temp'), {recursive: true});
  // Exact-plan review is keyboard operable and remains stable while history polls.
  await evaluate("document.querySelectorAll('#conversations button')[0].click()");
  await until("!!document.querySelector('[data-approval-id]')", 'proposal history');
  await evaluate("document.querySelector('[data-approval-id]').click()");
  await until("!!reviewedAction && !reviewBusy", 'loaded action review');
  assert.equal(await evaluate("document.activeElement.id"), 'review-title');
  assert.ok((await evaluate("document.getElementById('review-content').textContent")).includes('owner/sandbox'));
  for (const width of [320, 390, 768, 1360]) {
    await cdp('Emulation.setDeviceMetricsOverride', {width,height:844,deviceScaleFactor:1,mobile:width<500});
    assert.equal(await evaluate('document.documentElement.scrollWidth <= window.innerWidth'), true, `Page overflow at ${width}`);
    assert.equal(await evaluate("document.getElementById('action-review').scrollWidth <= document.getElementById('action-review').clientWidth"), true, `Review overflow at ${width}`);
    if ([390,1360].includes(width)) {
      const shot = await cdp('Page.captureScreenshot', {format:'png'});
      await fs.writeFile(path.join(root, `.setup-temp/t26-review-${width}.png`), Buffer.from(shot.data,'base64'));
    }
  }
  await cdp('Input.dispatchKeyEvent', {type:'keyDown',key:'Tab',code:'Tab',windowsVirtualKeyCode:9});
  await cdp('Input.dispatchKeyEvent', {type:'keyUp',key:'Tab',code:'Tab',windowsVirtualKeyCode:9});
  assert.equal(await evaluate("document.getElementById('action-review').contains(document.activeElement)"), true);
  await evaluate("document.getElementById('approve-action').focus()");
  await cdp('Input.dispatchKeyEvent', {type:'keyDown',key:' ',code:'Space',windowsVirtualKeyCode:32});
  await cdp('Input.dispatchKeyEvent', {type:'keyUp',key:' ',code:'Space',windowsVirtualKeyCode:32});
  await until("reviewedAction?.status === 'approved' && !reviewBusy", 'approved simulation');
  await evaluate("document.getElementById('resume-action').click()");
  await until("reviewedAction?.job_status === 'completed' && !reviewBusy", 'simulation completed');
  assert.equal(await evaluate("document.getElementById('resume-action').disabled"), true);
  await cdp('Input.dispatchKeyEvent', {type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
  await cdp('Input.dispatchKeyEvent', {type:'keyUp',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
  assert.equal(await evaluate("document.getElementById('action-review').open"), false);
  assert.equal(await evaluate("document.activeElement.dataset.approvalId"), fixtureInfo.approval_id);
  // Lose the reply after the server accepts the submission; recovery must only read.
  await evaluate(`window.jobPosts=0; const actualFetch=window.fetch; window.fetch=async (...args)=>{const response=await actualFetch(...args); if(args[0]==='/api/jobs'){window.jobPosts++; if(window.jobPosts===1) throw new TypeError('Simulated lost response');} return response;}; document.getElementById('new-conversation').click(); document.getElementById('message').value='recover one saved job'; document.getElementById('chat-form').requestSubmit();`);
  await until("document.getElementById('job-status').textContent.includes('running')", 'running progress after response loss');
  const recoveredId = await evaluate("document.querySelector('#messages .saved-job').dataset.jobId");
  assert.equal(await evaluate('window.jobPosts'), 1, 'Reconnect must never POST automatically');
  await cdp('Page.reload');
  await until("document.getElementById('job-status').textContent.includes('completed')", 'completion after reload');
  assert.equal(await evaluate("document.querySelector('#messages .saved-job').dataset.jobId"), recoveredId);
  assert.equal(await evaluate("document.querySelectorAll('#messages .message.user').length"), 1);
  // Follow-up stays in the same conversation and cancellation stops the real loop.
  await evaluate("document.getElementById('message').value='cancel this job'; document.getElementById('chat-form').requestSubmit();");
  await until("document.getElementById('job-status').textContent.includes('running')", 'second running job');
  await evaluate("document.getElementById('cancel-job').click();");
  await until("document.getElementById('job-status').textContent.includes('cancelled')", 'cancelled saved job');
  assert.equal(await evaluate("document.querySelectorAll('#messages .saved-job').length"), 2);
  // Expiry removes private UI including an open action review.
  await evaluate(`openReview(${JSON.stringify(fixtureInfo.approval_id)})`);
  await until("!!reviewedAction && !reviewBusy", 'review before session expiry');
  await evaluate("document.getElementById('message').value='preserve my unsent draft'; document.getElementById('message').dispatchEvent(new Event('input')); fetch('/api/logout',{method:'POST'}).then(()=>document.getElementById('refresh').click());");
  await until("document.getElementById('workspace').hidden", 'expired session gate');
  assert.equal(await evaluate("document.getElementById('message').value"), 'preserve my unsent draft');
  assert.equal(await evaluate("document.getElementById('action-review').open"), false);
  assert.equal(await evaluate("document.getElementById('review-content').textContent"), '');
  assert.equal(await evaluate("document.activeElement.id"), 'owner-secret');
  await evaluate("document.getElementById('owner-secret').value='browser-integration-secret-'.repeat(3); document.getElementById('login-form').requestSubmit();");
  await until("!document.getElementById('workspace').hidden && document.querySelectorAll('#messages .saved-job').length===2", 'relogin restores history');
  await fs.mkdir(path.join(root, '.setup-temp'), {recursive: true});
  const desktop = await cdp('Page.captureScreenshot', {format:'png'});
  await fs.writeFile(path.join(root, '.setup-temp/t25-desktop.png'), Buffer.from(desktop.data,'base64'));
  await cdp('Emulation.setDeviceMetricsOverride', {width:390,height:844,deviceScaleFactor:1,mobile:true});
  await wait(200);
  assert.equal(await evaluate('document.documentElement.scrollWidth <= window.innerWidth'), true, 'Narrow layout must not overflow');
  const mobile = await cdp('Page.captureScreenshot', {format:'png',captureBeyondViewport:true});
  await fs.writeFile(path.join(root,'.setup-temp/t25-mobile.png'),Buffer.from(mobile.data,'base64'));
  await evaluate("document.getElementById('logout').click();");
  await until("document.getElementById('workspace').hidden", 'explicit logout');
  assert.equal(await evaluate("document.getElementById('messages').children.length"),0);
  assert.equal(await evaluate("document.getElementById('message').value"),'');
  console.log('PASS: real Chrome exact-plan review, keyboard approval, single-use simulation, 320/390/768/1360px layouts, focus and review privacy on expiry; login/history/evidence, lost-response recovery, reload without duplicate jobs, follow-up, cancellation, expiry/draft/relogin, narrow layout and logout');
} finally {
  if (socket && socket.readyState === WebSocket.OPEN) {
    try { await cdp('Browser.close',{},false); } catch {}
    socket.close();
  }
  if (browser && browser.exitCode === null) { browser.kill(); await wait(500); }
  // Fixture state is temporary; terminate the isolated test process after browser requests finish.
  if (stopFile) await fs.writeFile(stopFile, 'stop');
  for (let attempt = 0; fixture.exitCode === null && attempt < 50; attempt++) await wait(100);
  if (fixture.exitCode === null) fixture.kill();
  const resolvedProfile = path.resolve(profile);
  assert.ok(resolvedProfile.startsWith(path.resolve(os.tmpdir()) + path.sep) && path.basename(resolvedProfile).startsWith('agent-t25-chrome-'));
  await fs.rm(resolvedProfile,{recursive:true,force:true,maxRetries:5,retryDelay:200});
}
