// End-to-end simulated code-factory run: stub fetch + DOM, no real API key.
// Covers bad-default migration, limit:0 clone failover, plan filenames, assembly, bundle.
// Run from repo root: node tests/factory_page/test17-sim.cjs
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const html=fs.readFileSync('docs/factory/index.html','utf8');
const script=html.match(/<script>([\s\S]*)<\/script>/)[1];
class El{constructor(tag='div'){this.tagName=tag;this.children=[];this.style={};this.dataset={};this._text='';this.value='';this.checked=false;this.disabled=false;this.className='';this.placeholder='';
 this.classList={_s:new Set(),toggle:(c,on)=>{on?this.classList._s.add(c):this.classList._s.delete(c)},add:c=>this.classList._s.add(c),contains:c=>this.classList._s.has(c)};}
 set textContent(v){this._text=String(v);this.children=[]} get textContent(){return this._text+this.children.map(c=>c.textContent).join('')}
 append(...kids){this.children.push(...kids)} replaceChildren(...kids){this.children=[...kids];this._text=''}
 click(){if(this.onclick)return this.onclick()}}
const ids=['key','keystate','savekey','forget','loadmodels','selall','selnone','tickcount','modelstatus','filter','models','orchestrator','clones','modecode','modegeneral','imageoutrow','imageout','run','runstatus','download','copyfinal','bundlestatus','final','plan','results','log','goal'];
const els={};ids.forEach(id=>els[id]=new El(id==='select'?'select':'div'));
els.clones.value='3';
const store=new Map([['hub.key',JSON.stringify('sim-key-not-real')],['hub.orchestrator','deep-research-pro-preview'],['hub.ticked',JSON.stringify(['deep-research-pro-preview','gemini-3-pro-preview'])],['hub.mode','code']]);
const localStorage={getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>store.set(k,String(v)),removeItem:k=>store.delete(k)};
const MODELS=['deep-research-pro-preview','gemini-3-pro-preview','gemini-3.5-flash-lite','gemini-3.1-flash-lite','gemma-4-31b','gemini-4-hydrogen','gemini-2.5-flash-image-preview','gemini-2.5-flash-image'];
const calls=[];let bundleText='';
const resp=(status,obj)=>({ok:status<300,status,text:async()=>typeof obj==='string'?obj:JSON.stringify(obj)});
const gen=text=>({candidates:[{content:{parts:[{text}]},finishReason:'STOP'}],usageMetadata:{totalTokenCount:123}});
async function fetchStub(url,opts={}){calls.push(url);
 if(url.includes('models?pageSize'))return resp(200,{models:MODELS.map(id=>({name:'models/'+id,displayName:id,supportedGenerationMethods:['generateContent']}))});
 const id=url.match(/models\/([^:]+):generateContent/)[1];
 const prompt=JSON.parse(opts.body).contents[0].parts[0].text;
 if(id==='gemini-3.5-flash-lite')return resp(429,{error:{code:429,message:'Quota exceeded, limit: 0, model: gemini-3.5-flash-lite, free tier',status:'RESOURCE_EXHAUSTED'}});
 if(prompt.toLowerCase().includes('split this build'))return resp(200,gen(JSON.stringify([
   {filename:'cli.py',prompt:'python CLI, imports core.run(argv), shared conventions: stdlib only'},
   {filename:'core.py',prompt:'python core, exports run(argv), stdlib only'},
   {filename:'README.md',prompt:'markdown readme for cli.py and core.py'}])));
 if(prompt.includes('Assemble the handoff'))return resp(200,gen('FILE LIST cli.py core.py README.md. HOW THEY CONNECT cli imports core. RUN python cli.py. GAPS none seen. STILL NEEDS TESTING run it. UNTESTED.'));
 const fn=(prompt.match(/COMPLETE file (\S+)/)||[])[1]||'file.txt';
 return resp(200,gen('```python\n# '+fn+' complete\ndef main():\n    return 0\n```\nNotes: connects as specified.'));
}
const sandbox={console,localStorage,fetch:fetchStub,setTimeout,clearTimeout,AbortController,
 document:{getElementById:id=>els[id],createElement:t=>new El(t)},
 navigator:{clipboard:{writeText:async()=>{}}},
 Blob:class{constructor(parts){bundleText=parts.join('')}},
 URL:{createObjectURL:()=>'blob:sim',revokeObjectURL:()=>{}}};
sandbox.window=sandbox;vm.createContext(sandbox);vm.runInContext(script,sandbox);
(async()=>{const tick=()=>new Promise(r=>setTimeout(r,10));await tick();await tick();
 // migration asserts
 assert.strictEqual(store.get('hub.orchestrator'),'gemini-4-hydrogen','orchestrator migrated to hydrogen, got '+store.get('hub.orchestrator'));
 const ticks=JSON.parse(store.get('hub.ticked'));
 assert.ok(ticks.length&&ticks.every(t=>!/pro|preview|deep-research|image/.test(t)),'ticks migrated clean: '+ticks);
 assert.ok(els.modelstatus.textContent.includes('8 models'),'model list loaded: '+els.modelstatus.textContent);
 console.log('PASS migration: orchestrator='+store.get('hub.orchestrator')+' ticks='+ticks.join(','));
 els.goal.value='build a python CLI that counts words in a file';
 await els.run.onclick();await tick();
 const genCalls=calls.filter(u=>u.includes('generateContent'));
 console.log('generateContent calls:',genCalls.map(u=>u.match(/models\/([^:]+)/)[1]).join(' -> '));
  assert.ok(els.plan.textContent.includes('cli.py')&&els.plan.textContent.includes('core.py'),'plan filenames');
 assert.ok(els.results.textContent.includes('# cli.py complete'),'clone1 file after failover');
 assert.ok(els.results.textContent.includes('free-tier limit 0'),'429 limit0 one-line shown');
 assert.ok(els.results.textContent.includes('answered by gemini-3.1-flash-lite after 1 failed'),'failover note');
 assert.ok(els.final.textContent.includes('FILE LIST'),'assembly shown');
 assert.strictEqual(els.download.disabled,false,'download enabled');
 assert.ok(/Done · 3\/3 clones answered/.test(els.runstatus.textContent),'runstatus: '+els.runstatus.textContent);
 console.log('PASS run: '+els.runstatus.textContent);
 await els.download.onclick();
 for(const s of ['counts words','cli.py','core.py','README.md','FILE LIST','Untested'])assert.ok(bundleText.includes(s),'bundle contains '+s);
 console.log('PASS bundle '+bundleText.length+' chars, contains goal/plan/files/assembly/untested');
 console.log('ALL SIM ASSERTIONS PASSED');
})().catch(e=>{console.error('SIM FAIL',e);process.exit(1)});
