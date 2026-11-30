import test from 'node:test';
import assert from 'node:assert/strict';
import {createGraphApi} from './api.js';
import {fixtureVersion,fixtureResponse} from './mock.js';
import {sourceShortcuts,PROJECT_TICKERS,projectCompanies,discoverCompanies,matchingCompanies,preferredCandidate,matchingEdges,topicGraph,relationSentence,TOPICS} from './graphDiscovery.js';
const version=id=>({graph_version_id:id,status:'READY'});

test('company picker discovers every published version with at most three concurrent requests',async()=>{
  let active=0,peak=0;const calls=[];
  const api={entities:async(params,{signal})=>{
    active++;peak=Math.max(peak,active);calls.push(params);
    assert.equal(params.type,'Company');assert.equal(params.limit,50);
    await new Promise(resolve=>setTimeout(resolve,2));active--;
    return {items:[{id:`node-${params.graph_version_id}`,ticker:'VCB',type:'Company',label:'Vietcombank'}]};
  }};
  const result=await discoverCompanies(api,Array.from({length:7},(_,i)=>version(`v${i}`)));
  assert.equal(calls.length,7);assert.equal(peak,3);assert.equal(result.companies.length,1);
  assert.equal(result.companies[0].candidates.length,7);
});

test('names alone do not merge identities; company search accepts Vietnamese without accents',async()=>{
  const api={entities:async p=>({items:[{id:p.graph_version_id,type:'Company',label:'Công ty giống tên'}]})};
  const result=await discoverCompanies(api,[version('a'),version('b')]);
  assert.equal(result.companies.length,2);
  assert.equal(matchingCompanies(result.companies,'cong ty giong ten').length,2);
  assert.equal(matchingCompanies(result.companies,'not found').length,0);
});

test('remote company search reaches versions even when the initial 50-row catalog was truncated',async()=>{
  const calls=[];
  const api={entities:async params=>{calls.push(params);return {items:params.q==='ICT'?[{id:'ict',ticker:'ICT',type:'Company',label:'Công ty ICT'}]:[],truncated:!params.q};}};
  const first=await discoverCompanies(api,[version('v')]);assert.equal(first.truncated,true);
  const found=await discoverCompanies(api,[version('v')],undefined,'ICT');
  assert.equal(found.companies[0].ticker,'ICT');assert.equal(calls[1].q,'ICT');
});

test('unknown publication dates require a source choice, while a pinned version stays pinned',()=>{
  const company={candidates:[{node:{id:'a'},version:version('a')},{node:{id:'b'},version:version('b')}]};
  assert.equal(preferredCandidate(company),null);
  assert.equal(preferredCandidate(company,'b'),company.candidates[1]);
  company.candidates[0].version.published_at='2026-11-25T00:00:00Z';
  company.candidates[1].version.published_at='2026-11-26T00:00:00Z';
  assert.equal(preferredCandidate(company),company.candidates[1]);
  company.candidates.push({...company.candidates[1],node:{id:'another-b'}});
  assert.equal(preferredCandidate(company,'b'),null);
});

test('partial discovery errors and truncation are visible, and auth never falls back to a partial catalog',async()=>{
  const api={entities:async p=>{if(p.graph_version_id==='broken')throw Object.assign(new Error('offline'),{status:503});return {items:[{id:'ok',type:'Company',label:'A'}],truncated:true};}};
  const partial=await discoverCompanies(api,[version('ok'),version('broken')]);
  assert.equal(partial.companies.length,1);assert.equal(partial.errors.length,1);assert.equal(partial.truncated,true);
  await assert.rejects(()=>discoverCompanies(api,[version('broken')]),/offline/);
  await assert.rejects(()=>discoverCompanies({entities:async()=>{throw Object.assign(new Error('forbidden'),{status:403});}},[version('a')]),/forbidden/);
  const controller=new AbortController();controller.abort();
  await assert.rejects(()=>discoverCompanies(api,[version('a')],controller.signal),e=>e.name==='AbortError');
});

test('empty published graph never manufactures companies or source facts',async()=>{
  assert.deepEqual(await discoverCompanies({entities:async()=>{throw Error('must not call');}},[]),{companies:[],errors:[],truncated:false});
  const result=await discoverCompanies({entities:async()=>({items:[]})},[version('a')]);
  assert.equal(result.companies.length,0);
});

test('event topic keeps its connecting role edge visible but does not count it as an event',async()=>{
  const api=createGraphApi({fetchImpl:async(url,{signal})=>{
    const parsed=new URL(url,'http://test.local');
    const params=Object.fromEntries(parsed.searchParams);
    params.relation_type=parsed.searchParams.getAll('relation_type');
    params.hops=Number(params.hops);params.limit=Number(params.limit);
    const data=await fixtureResponse(parsed.pathname.slice('/api/graph'.length),params,'success',signal);
    return {ok:true,status:200,json:async()=>data};
  }});
  const graph=await api.graph({graph_version_id:fixtureVersion,entity_id:'fixture:company',hops:2,limit:50,relation_type:[],from:null,to:null});
  const scoped=topicGraph(graph,'fixture:company','events');
  assert.deepEqual(matchingEdges(graph,'events').map(e=>e.id),['fixture:involves']);
  assert.equal(scoped.edges.length,2);
  assert.equal(scoped.edges.find(e=>e.id==='fixture:role').contextOnly,true);
  assert.equal(scoped.edges.find(e=>e.id==='fixture:involves').contextOnly,false);
  assert.equal(graph.edges.some(e=>e.contextOnly),false);
  assert.deepEqual(topicGraph(graph,'fixture:company','owners').edges,[]);
  assert.deepEqual(topicGraph(graph,'fixture:company','owners').nodes.map(n=>n.id),['fixture:company']);
  for(const t of TOPICS)assert.ok(Array.isArray(matchingEdges(graph,t.id)));
});

test('readable statements preserve relationship direction and resignation requests',()=>{
  const nodes=[{id:'p',label:'Người A'},{id:'c',label:'Công ty B'}];
  assert.equal(relationSentence({source:'p',target:'c',type:'HOLDS_ROLE',attributes:{position:'Chủ tịch'}},nodes),'Người A giữ chức Chủ tịch tại Công ty B');
  assert.match(relationSentence({source:'p',target:'c',type:'REQUESTS_RESIGNATION'},nodes),/đề nghị từ nhiệm/);
  assert.equal(relationSentence({source:'c',target:'p',type:'APPOINTS',attributes:{position:'Giám đốc'}},nodes),'Công ty B bổ nhiệm Người A giữ chức Giám đốc');
});


test('project entry shows only the ten registered tickers, excluding subsidiaries and test companies',()=>{
  const roots=PROJECT_TICKERS.map(ticker=>({ticker,label:ticker,candidates:[]}));
  const unrelated=[{ticker:'SSI',label:'SSI'},{ticker:'',label:'Công ty TNHH Giáo dục FPT'},{label:'Công ty Alpha'},{label:'FPT'}];
  assert.deepEqual(projectCompanies([...roots,...unrelated]),roots);
  assert.equal(projectCompanies([...roots,...unrelated]).length,10);
  assert.equal(projectCompanies(unrelated).length,0);
});

test('source navigation exposes personnel sources without mixing versions or inventing evidence',()=>{
  const company={candidates:[{node:{id:'c1'},index:0,version:version('v1')},{node:{id:'c2'},index:1,version:{...version('v2'),serving_scope:'SOURCE_DOCUMENT_ASSERTIONS'}}]};
  const links=sourceShortcuts(company,'v1');
  assert.equal(links.length,1);assert.match(links[0].label,/Mở nhân sự/);
  assert.equal(links[0].candidate,company.candidates[1]);
  assert.equal(links[0].evidence,undefined);assert.equal(links[0].type,undefined);
  assert.deepEqual(sourceShortcuts(null,'v1'),[]);
  assert.equal(sourceShortcuts(company,'v2')[0].candidate.version.graph_version_id,'v1');
});
