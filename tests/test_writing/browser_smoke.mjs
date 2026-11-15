/** Real DOM and network walkthrough, no application API interception or fixture responses. */
import { spawn } from 'node:child_process';
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
const fixture = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const profile = mkdtempSync('/tmp/opencode/writing-chrome-');
const chrome = spawn('google-chrome', ['--headless=new', '--no-sandbox', '--disable-dev-shm-usage', '--remote-debugging-port=0', `--user-data-dir=${profile}`, '--no-first-run', 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'] });
let stage = 'chrome startup', ws, inspect, networkDiagnostics;
try {
    const endpoint = await new Promise((resolve, reject) => {
        let buffer = '';
        const timeout = setTimeout(() => reject(new Error('Chrome startup timeout')), 15000);
        chrome.stderr.on('data', chunk => { buffer += chunk; const match = buffer.match(/DevTools listening on (ws:\/\/[^\s]+)/); if (match) { clearTimeout(timeout); resolve(match[1]); } });
        chrome.on('error', reject);
    });
    ws = new WebSocket(endpoint);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
    let sequence = 0, session;
    const pending = new Map(), network = [];
    networkDiagnostics = () => network.filter(e => e.response.url.includes('/api/')).map(e => ({path: new URL(e.response.url).pathname, status: e.response.status, type: e.type}));
    ws.onmessage = event => {
        const message = JSON.parse(event.data);
        if (message.id) { const task = pending.get(message.id); pending.delete(message.id); if (task) message.error ? task.reject(new Error(message.error.message)) : task.resolve(message.result); }
        if (message.method === 'Network.responseReceived') network.push(message.params);
    };
    function send(method, params = {}, page = true) {
        const id = ++sequence;
        const promise = new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
        ws.send(JSON.stringify({ id, method, params, ...(page && session ? { sessionId: session } : {}) }));
        return promise;
    }
    const target = await send('Target.createTarget', { url: 'about:blank' }, false);
    session = (await send('Target.attachToTarget', { targetId: target.targetId, flatten: true }, false)).sessionId;
    await send('Runtime.enable'); await send('Page.enable'); await send('Network.enable');
    await send('Page.bringToFront');
    await send('Emulation.setDeviceMetricsOverride', { width: 430, height: 932, deviceScaleFactor: 1, mobile: false });
    async function evaluate(expression) {
        const result = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
        if (result.exceptionDetails) throw new Error('DOM action failed');
        return result.result?.value;
    }
    inspect = evaluate;
    const wait = (expression, timeout = 20000) => evaluate(`new Promise((resolve,reject)=>{const start=performance.now();function check(){if(${expression})resolve(true);else if(performance.now()-start>${timeout})reject(new Error('Condition timed out'));else setTimeout(check,50)}check()})`);
    async function navigate(route) { await send('Page.navigate', { url: fixture.base_url + '/#/' + route }); }
    async function text(value, timeout) { await wait(`document.body?.innerText.includes(${JSON.stringify(value)})`, timeout); }
    async function click(label) {
        const value = JSON.stringify(label);
        await wait(`[...document.querySelectorAll('uni-button,button,.u-button')].some(e=>e.textContent.trim()===${value} && e.getClientRects().length && !e.hasAttribute('disabled'))`);
        await evaluate(`{const e=[...document.querySelectorAll('uni-button,button,.u-button')].find(e=>e.textContent.trim()===${value} && e.getClientRects().length && !e.hasAttribute('disabled'));e.click()}`);
    }
    async function fill(selector, value) {
        await wait(`document.querySelector(${JSON.stringify(selector)})`);
        await evaluate(`{let e=document.querySelector(${JSON.stringify(selector)});if(!['INPUT','TEXTAREA'].includes(e.tagName))e=e.querySelector('input,textarea');e.focus();Object.getOwnPropertyDescriptor(e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype,'value').set.call(e,${JSON.stringify(value)});e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}))}`);
    }
    async function login(label, route) {
        stage = `${label} normal login render`;
        await navigate('modules/auth/pages/login?returnUrl=' + encodeURIComponent('/' + route));
        await text('CAMS Login');
        stage = `${label} normal login email field`;
        await fill('input[type="text"]', fixture.accounts[label].email);
        stage = `${label} normal login password field`;
        await fill('input[type="password"]', fixture.accounts[label].password);
        stage = `${label} normal login submit`;
        await click('Sign in');
        stage = `${label} normal login redirect`;
        await wait(`!location.hash.includes('/auth/pages/login')`);
    }
    async function screenshot(name) {
        const image = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
        writeFileSync(join(fixture.output, name + '.png'), Buffer.from(image.data, 'base64'));
    }
    async function response(path, methodStart = 0) {
        // Network events are used only for assertion/IDs, never to satisfy app requests.
        for (let attempt = 0; attempt < 800; attempt++) {
            const item = network.slice(methodStart).find(e => e.type !== 'Preflight' && e.response.mimeType.includes('json') && new URL(e.response.url).pathname.endsWith(path) && e.response.status < 300);
            if (item) {
                try { const body = await send('Network.getResponseBody', { requestId: item.requestId }); return JSON.parse(body.body); } catch { /* Wait for loadingFinished, not a synthetic response. */ }
            }
            await evaluate('new Promise(resolve=>setTimeout(resolve,50))');
        }
        throw new Error('Expected successful network operation missing');
    }

    await login('author', `modules/writing/pages/activity-reflections?activityId=${fixture.activity_id}`);
    stage = 'reflection eligibility'; await click('Write a reflection');
    await text('Private writing editor');
    stage = 'save draft';
    const body = 'Learning together changes how we see our campus. '.repeat(12).trim();
    await fill('#writing-body', body);
    const draftStart = network.length;
    await click('Save draft privately');
    const draft = await response('/posts', draftStart);
    await text('No unsaved changes');
    stage = 'recover draft';
    await navigate(`modules/writing/pages/editor?post_id=${draft.id}`);
    await wait(`document.querySelector('#writing-body textarea')?.value===${JSON.stringify(body)} || document.querySelector('textarea#writing-body')?.value===${JSON.stringify(body)}`);
    stage = 'publish'; await click('Preview publication'); await text('Publication preview');
    await screenshot('student-preview');
    const publishStart = network.length;
    await click('Publish now');
    const post = await response(`/posts/${draft.id}/publish`, publishStart);
    await text('Edit published writing');

    await login('peer', `modules/writing/pages/post-detail?id=${post.id}`);
    stage = 'peer qualified read'; await text(body); await text('Post comment');
    await screenshot('peer-detail');
    await response(`/posts/${post.id}/reads`, network.length);
    stage = 'peer like/comment'; await click('Like post');
    await text('Unlike post');
    await fill('[aria-label="Comment body"]', 'This reflection helped me think more deeply about campus learning. '.repeat(2));
    await click('Post comment'); await text('Reply to comment');

    await login('author', `modules/writing/pages/post-detail?id=${post.id}`);
    stage = 'author reply and hide'; await text('Hide this comment'); await click('Reply to comment');
    await fill('[aria-label="Reply body"]', 'Thank you for reading carefully and sharing your perspective. '.repeat(2));
    await click('Send reply'); await text('Load replies (1)');
    await click('Hide this comment');
    await wait(`document.querySelector('.uni-modal__btn_primary')`);
    await evaluate(`document.querySelector('.uni-modal__btn_primary').click()`);
    await text('Comment unavailable');
    await screenshot('author-tombstone');

    await login('peer', `modules/writing/pages/post-detail?id=${post.id}`);
    stage = 'report post'; await text(body); await click('Report post');
    await text('Submit report');
    const reportStart = network.length;
    await click('Submit report');
    const report = await response(`/posts/${post.id}/reports`, reportStart);

    await text(`Report #${report.report_id}`);
    await click('Close report');
    stage = 'peer tombstone visibility'; await text(body); await text('Comment unavailable');
    await screenshot('student-reported-post');
    process.stdout.write(JSON.stringify({ completed: true, post_id: post.id, report_id: report.report_id }));
} catch (error) {
    // Do not dump DOM, response payloads, tokens, reasons or revealed identity.
    process.stderr.write(`Browser walkthrough failed at: ${stage}. ${error.message}\n`);
    if (networkDiagnostics) process.stderr.write(JSON.stringify({network: networkDiagnostics()}) + '\n');
    if (inspect) {
        try {
            const diagnostics = await inspect(`({ready:document.readyState,path:location.hash.split('?')[0],inputs:[...document.querySelectorAll('input')].map(e=>({placeholder:e.placeholder,type:e.type})),buttons:[...document.querySelectorAll('uni-button,button,.u-button')].map(e=>e.textContent.trim()).filter(s=>s.length<60)})`);
            process.stderr.write(JSON.stringify(diagnostics) + '\n');
        } catch { /* Navigation may have destroyed the context. */ }
    }
    process.exitCode = 1;
} finally {
    ws?.close();
    chrome.kill('SIGTERM');
    await new Promise(resolve => { if (chrome.exitCode !== null) resolve(); else chrome.once('exit', resolve); });
    rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
}
