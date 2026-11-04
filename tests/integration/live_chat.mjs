// Explicit real Chrome test; Node 24 built-ins only. No package install required.
import {spawn} from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import assert from 'node:assert/strict';

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const root = process.cwd();
const githubMode = process.argv.includes('--github');
const label = githubMode ? 't42' : 't41';
const profile = await fs.mkdtemp(path.join(os.tmpdir(), 'agent-t41-chrome-'));
let browser;
let socket;
let nextId = 0;
const calls = new Map();
const fixture = spawn(path.join(root, '.venv/Scripts/python.exe'), ['-m', 'tests.integration.live_browser_fixture'], {cwd: root, windowsHide: true, env: {...process.env, AGENT_TEST_GITHUB: githubMode ? '1' : '0'}, stdio: ['pipe', 'pipe', 'pipe']});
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
  await evaluate("document.getElementById('owner-secret').value='browser-live-fixture-secret-'.repeat(3); document.getElementById('login-form').requestSubmit();");
  await until("!document.getElementById('workspace').hidden", 'authenticated workspace');
  await fs.mkdir(path.join(root, '.setup-temp'), {recursive: true});
  await evaluate("document.getElementById('live-panel').open = true");
  await wait(300);
  assert.equal(await evaluate("fetch('/api/fixture-status').then(r=>r.json()).then(v=>v.simulated_provider_calls)"), 0);
  if (githubMode) {
    await evaluate("document.getElementById('live-github').click(); document.getElementById('live-form').requestSubmit()");
    assert.equal(await evaluate("fetch('/api/fixture-status').then(r=>r.json()).then(v=>v.simulated_provider_calls)"), 0);
    await evaluate("document.getElementById('live-revision').value='a'.repeat(40); document.getElementById('live-path').value='README.md'");
  }
  await evaluate("document.getElementById('live-message').value = 'Explain the staged model boundary.'; document.getElementById('live-form').requestSubmit()");
  await until("document.getElementById('live-status').textContent.includes('completed')", 'saved live result');
  assert.ok(await evaluate("document.getElementById('live-result').textContent.includes('Simulated browser fixture answer.')"));
  assert.equal(await evaluate("window.injected === true"), false);
  if (githubMode) {
    assert.ok(await evaluate("document.getElementById('live-evidence').textContent.includes('Dileesha001/personal-dev-agent-sandbox')"));
    assert.ok(await evaluate("document.getElementById('live-evidence').textContent.includes('a'.repeat(40))"));
  }
  assert.equal(await evaluate("fetch('/api/fixture-status').then(r=>r.json()).then(v=>v.simulated_provider_calls)"), 1);
  await cdp('Page.reload');
  await until("!document.getElementById('workspace').hidden", 'authenticated reconnect');
  await evaluate("document.getElementById('live-panel').open = true");
  await until("document.getElementById('live-status').textContent.includes('completed')", 'restored live result');
  assert.equal(await evaluate("fetch('/api/fixture-status').then(r=>r.json()).then(v=>v.simulated_provider_calls)"), 1);
  await evaluate("document.getElementById('live-panel').scrollIntoView({block:'start'})");
  let screenshot = await cdp('Page.captureScreenshot', {format:'png'});
  await fs.writeFile(`.setup-temp/${label}-live-desktop.png`, Buffer.from(screenshot.data,'base64'));
  await cdp('Emulation.setDeviceMetricsOverride', {width:390,height:844,deviceScaleFactor:1,mobile:true});
  await evaluate("document.getElementById('live-panel').scrollIntoView({block:'start'})");
  assert.ok(await evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'Mobile layout must not overflow');
  screenshot = await cdp('Page.captureScreenshot', {format:'png'});
  await fs.writeFile(`.setup-temp/${label}-live-mobile.png`, Buffer.from(screenshot.data,'base64'));
  const evidence = {browser:'Chrome headless', simulated_provider:true, real_aws_calls:0,
    explicit_submission_only:true, saved_result:true, reload_does_not_repeat_model:true,
    untrusted_result_rendered_as_text:true, github_context:githubMode};
  await fs.writeFile(`.setup-temp/${label}-browser-fixture.json`, JSON.stringify(evidence,null,2));
  console.log(JSON.stringify(evidence));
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
  assert.ok(resolvedProfile.startsWith(path.resolve(os.tmpdir()) + path.sep) && path.basename(resolvedProfile).startsWith('agent-t41-chrome-'));
  await fs.rm(resolvedProfile,{recursive:true,force:true,maxRetries:5,retryDelay:200});
}
