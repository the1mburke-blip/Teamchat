const fs = require('fs');
const path = require('path');
const vm = require('vm');
let calls = [];
let comment = null;
const ctx = {
  GH_API: 'https://api.github.com',
  console,
  Date,
  JSON,
  String,
  Number,
  Array,
  RegExp,
  Error,
  PropertiesService: { getScriptProperties: () => ({ getProperty: () => null }) },
  Session: { getEffectiveUser: () => ({ getEmail: () => 'the1mburke@gmail.com' }) },
  newRun_: () => ({ gh: 'server-side-secret', repo: 'the1mburke-blip/Teamchat', branch: 'main', cache: {} }),
  http_: (R, method, url) => ({ code: 200, text: JSON.stringify({ id: 324897963 }) }),
  gh_: (R, method, path, body) => {
    calls.push({ method, path, body });
    if (method === 'POST' && path === 'issues/99/comments') {
      comment = { id: 77, body: body.body, user: { id: 324897963 }, created_at: '2026-12-04T10:00:00Z' };
      return { code: 201, text: JSON.stringify(comment) };
    }
    if (method === 'GET' && path === 'issues/comments/77') return { code: 200, text: JSON.stringify(comment) };
    if (method === 'GET' && path.startsWith('issues/99/comments')) return { code: 200, text: '[]', link: '' };
    return { code: 404, text: '{}' };
  },
  ghGet_: () => ({ code: 404, text: null })
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname, 'ChatBridge.gs'),'utf8'), ctx);
const snap = ctx.icarusChatSnapshot();
if (!Array.isArray(snap.comments) || snap.comments.length !== 0) throw new Error('snapshot failed');
const saved = ctx.icarusChatSend('Read-only bridge test', true);
if (!saved || saved.id !== 77 || !saved.body.startsWith('ICARUS_RUN LOOP: off\n')) throw new Error('send/readback failed');
if (calls.filter(x => x.method === 'POST').length !== 1 || calls.find(x => x.method === 'POST').path !== 'issues/99/comments') throw new Error('write escaped fixed inbox');
ctx.Session = { getEffectiveUser: () => ({ getEmail: () => 'other@example.com' }) };
let denied = false;
try { ctx.icarusChatSnapshot(); } catch (e) { denied = /Access denied/.test(e.message); }
if (!denied) throw new Error('owner check did not deny other account');
console.log('PASS snapshot; PASS server-side send/readback; PASS fixed issue target; PASS owner restriction');
