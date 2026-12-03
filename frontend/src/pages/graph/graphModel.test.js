import test from "node:test";
import { defaultGraphPositions, watchGraphUpdates, SOURCE_RELATION_TYPES } from "./graphModel.js";
import assert from "node:assert/strict";
import { createGraphApi } from "./api.js";
import { canExpand, expandForRelation, getVisibleGraph, validateGraph, validateRelation, evidenceLink } from "./graphModel.js";
import { bundleGraphEdges, compactLabel, defaultVersion, graphEdgeCurve, groupGraphEdges, relationLabel, relationNames, watchGraphSize } from './graphPresentation.js';
import { fixtureVersion, fixtureEvidence, fixtureRelation, fixtureResponse } from "./mock.js";
const query = { graph_version_id: fixtureVersion, entity_id: "fixture:company", hops: 2, limit: 50, relation_type: [], from: null, to: null };

test("canvas labels fit their line budget while retaining Vietnamese words", () => {
  assert.equal(compactLabel("  Nhân sự mẫu  ", 14, 2), "Nhân sự mẫu");
  assert.equal(compactLabel("Tổng công ty cổ phần đầu tư tài chính", 14, 2), "Tổng công ty\ncổ phần đầu t…");
  assert.equal(compactLabel("COMPANYTICKERABC", 6, 2), "COMPAN\nYTICK…");
});

test("parallel relationship curves remain separate for either direction", () => {
  const edges = [
    { id: "a", source: "first", target: "second" },
    { id: "b", source: "second", target: "first" },
    { id: "c", source: "first", target: "second" },
    { id: "d", source: "first", target: "third" },
  ];
  const groups = groupGraphEdges(edges);
  const [first, reverse, third, single] = edges.map(edge => graphEdgeCurve(edge, groups.get(edge.id)));
  assert.equal(first.type, reverse.type);
  assert.ok(third.roundness > first.roundness);
  assert.equal(single, false);
});

test("repeated relationship records share one arrow while each ID resolves to it", () => {
  const relation = { source: "first", target: "second", type: "HOLDS_ROLE", attributes: { position: "Chủ tịch" } };
  const context = { ...relation, id: "old", temporal: { as_of: "2024-12-31" }, contextOnly: true };
  const current = { ...relation, id: "new", temporal: { as_of: "2025-12-31" } };
  const otherRole = { ...relation, id: "role", attributes: { position: "Giám đốc" } };
  const reverse = { ...relation, id: "reverse", source: "second", target: "first" };
  const otherType = { ...relation, id: "former", type: "FORMER_ROLE" };
  const { drawn, byId } = bundleGraphEdges([context, current, otherRole, reverse, otherType]);
  assert.deepEqual(drawn, [current, otherRole, reverse, otherType]);
  assert.deepEqual(byId.get(context.id), [current, context]);
  assert.equal(byId.get(current.id), byId.get(context.id));
});
// Fixtures live exclusively in the test transport, never in the production client.
const fake = mode => createGraphApi({ fetchImpl: async (url, { signal }) => {
  const parsed = new URL(url, "http://test.local");
  const params = Object.fromEntries(parsed.searchParams);
  params.q ??= "";
  params.relation_type = parsed.searchParams.getAll("relation_type");
  for (const key of ["hops", "limit"]) if (params[key]) params[key] = Number(params[key]);
  try {
    const data = await fixtureResponse(parsed.pathname.slice("/api/graph".length), params, mode || "success", signal);
    return { ok: true, status: 200, json: async () => data };
  } catch (error) {
    if (error.name === "AbortError") throw error;
    return { ok: false, status: error.status || 503, json: async () => ({ detail: { code: error.code, message: error.message } }) };
  }
} });

test('entity searches keep all ten project tickers and their selected graph version', async () => {
  for (const ticker of ['VCB','BID','CTG','MBB','TCB','FPT','CMG','ELC','ITD','ICT']) {
    let requested;
    const api=createGraphApi({fetchImpl:async url=>{
      requested=new URL(url,'http://local');
      return {ok:true,status:200,json:async()=>({meta:{graph_version_id:'selected-version',status:'READY'},items:[{id:ticker,type:'Company'}]})};
    }});
    const result=await api.entities({graph_version_id:'selected-version',q:ticker,limit:50});
    assert.equal(requested.searchParams.get('q'),ticker);
    assert.equal(requested.searchParams.get('graph_version_id'),'selected-version');
    assert.equal(result.items[0].id,ticker);
  }
});

test('selecting a second-hop relation reveals that edge without replacing the graph', async () => {
  const graph = await fake().graph(query), initial = [query.entity_id];
  assert.equal(getVisibleGraph(graph, query.entity_id, initial).edges.some(e=>e.id==='fixture:involves'),false);
  const expanded = expandForRelation(graph, query.entity_id, initial, 'fixture:involves');
  const visible = getVisibleGraph(graph, query.entity_id, expanded);
  assert.equal(visible.edges.some(e=>e.id==='fixture:involves'),true);
  assert.equal(graph.edges.length,4);
  assert.equal(expandForRelation(graph,query.entity_id,expanded,'missing'),expanded);
  assert.equal(expandForRelation(graph,query.entity_id,expanded,'fixture:involves'),expanded);
});

test('versions use actual publication dates, never guessed UUID or report-year order', () => {
  assert.equal(defaultVersion([]),'');
  assert.equal(defaultVersion([{graph_version_id:'legacy'}]),'legacy');
  assert.equal(defaultVersion([{graph_version_id:'a'},{graph_version_id:'z'}]),'');
  assert.equal(defaultVersion([{graph_version_id:'a',published_at:'bad'},{graph_version_id:'z',published_at:'2026-11-26T00:00:00Z'}]),'');
  assert.equal(defaultVersion([{graph_version_id:'z',published_at:'2026-11-25T23:00:00Z'},{graph_version_id:'a',published_at:'2026-11-26T12:00:00+07:00'}]),'a');
});

test('empty, inconsistent and invalid evidence is rejected; unavailable links keep their quote', async () => {
  const graph=await fake().graph(query), edge=graph.edges[0];
  const original=fixtureRelation(edge.id);
  for(const evidence of [[],[{...original.evidence[0],quote:' '}],[...original.evidence,...original.evidence]]) {
    assert.throws(()=>validateRelation({...original,evidence},fixtureVersion,edge.id,edge));
  }
  const unavailable=structuredClone(original); unavailable.evidence[0].open={status:'UNAVAILABLE',reason:'DOCUMENT_NOT_FOUND'};
  assert.equal(validateRelation(unavailable,fixtureVersion,edge.id,edge),unavailable);
  const missingCount=structuredClone(graph); missingCount.edges[0].evidence_count=0;
  assert.throws(()=>validateGraph(missingCount,query));
});

test('all source predicates have readable labels and preserve supplied job titles', () => {
  for(const type of Object.keys(relationNames))assert.notEqual(relationLabel({type}),type);
  assert.equal(relationLabel({type:'HOLDS_ROLE',attributes:{position:'Chủ tịch HĐQT'}}),'Giữ chức vụ: Chủ tịch HĐQT');
  assert.equal(relationLabel({type:'REQUESTS_RESIGNATION',attributes:{position:'Giám đốc'}}),'Đề nghị từ nhiệm: Giám đốc');
});

test('actual canvas resize fits once; unchanged size, polling initialization and cleanup preserve view', async () => {
  let callback, disconnected=false, fits=0;
  class Observer { constructor(fn){callback=fn;} observe(){} disconnect(){disconnected=true;} }
  const stop=watchGraphSize({getBoundingClientRect:()=>({width:800,height:480})},()=>({redraw(){},fit(){fits++;}}),Observer);
  callback([{contentRect:{width:800,height:480}}]);
  await new Promise(r=>setTimeout(r,150));assert.equal(fits,0);
  callback([{contentRect:{width:400,height:480}}]);callback([{contentRect:{width:420,height:480}}]);
  await new Promise(r=>setTimeout(r,150));assert.equal(fits,1);
  callback([{contentRect:{width:420,height:480}}]);
  callback([{contentRect:{width:500,height:480}}]);stop();
  await new Promise(r=>setTimeout(r,150));assert.equal(fits,1);assert.equal(disconnected,true);
});

test("refresh on timer/focus/visibility, skip hidden tabs, release listeners", () => {
  let callback, count = 0, cleared = false;
  const listeners = new Map();
  const win = { setInterval: (fn, ms) => { assert.equal(ms, 30000); callback = fn; return 7; },
    clearInterval: id => { assert.equal(id, 7); cleared = true; },
    addEventListener: (name, fn) => listeners.set(name, fn), removeEventListener: name => listeners.delete(name) };
  const doc = { ...win, visibilityState: "visible" };
  const stop = watchGraphUpdates(() => count++, win, doc);
  callback(); listeners.get("focus")();
  doc.visibilityState = "hidden"; callback(); listeners.get("focus")();
  assert.equal(count, 2);
  doc.visibilityState = "visible"; listeners.get("visibilitychange")();
  assert.equal(count, 3);
  stop(); assert.equal(cleared, true); assert.equal(listeners.size, 0);
});

test("source claims preserve six predicates and cannot masquerade as global facts", async () => {
  for (const type of SOURCE_RELATION_TYPES) {
    const graph = structuredClone(await fake().graph(query));
    graph.meta.serving_scope = "SOURCE_DOCUMENT_ASSERTIONS";
    graph.edges.forEach(edge => {
      edge.type = type; edge.review.status = "SOURCE_REVIEWED";
      edge.attributes = { identity_scope: "SOURCE_OCCURRENCE", time_scope: "SOURCE_DOCUMENT_NOT_CURRENT_OFFICE", source_review_status: "APPROVED_IN_SOURCE_REPORT" };
    });
    assert.equal(validateGraph(graph, query), graph);
    delete graph.meta.serving_scope;
    assert.throws(() => validateGraph(graph, query));
  }
});

test("verified official source claims match backend contract and retain source-only safeguards", async () => {
  const graph = structuredClone(await fake().graph(query));
  graph.meta.serving_scope = "SOURCE_DOCUMENT_ASSERTIONS";
  graph.meta.contract_version = "official-person-source-claims-v1";
  graph.edges.forEach(edge => {
    edge.type = "HOLDS_ROLE";
    edge.review = {status: "SOURCE_VERIFIED", reviewer: null, reviewed_at: null};
    edge.attributes = {identity_scope: "SOURCE_OCCURRENCE", time_scope: "SOURCE_DOCUMENT_NOT_CURRENT_OFFICE",
      source_review_status: "VERIFIED_EXACT_OFFICIAL_SOURCE", verification_method: "EXACT_OFFICIAL_HTML_CARD_V1",
      observed_at: "2026-12-02T06:56:59.428148+00:00"};
  });
  assert.equal(validateGraph(graph, query), graph);
  for (const mutate of [g => delete g.meta.serving_scope, g => delete g.meta.contract_version,
    g => g.edges[0].review.status = "REJECTED", g => delete g.edges[0].attributes.observed_at,
    g => g.edges[0].attributes.verification_method = "UNVERIFIED",
    g => g.edges[0].attributes.time_scope = "CURRENT_OFFICE",
    g => g.edges[0].evidence_count = 0]) {
    const invalid = structuredClone(graph); mutate(invalid);
    assert.throws(() => validateGraph(invalid, query));
  }
});

test("ELCOM initial layout keeps the Datanova–Smartek edge clear of the root and other spokes", () => {
  const peers = ["VFT", "ElcomPrime", "Datanova", "HaNoi", "BacKan", "Smartek", "ELCOMSoftware"];
  const nodes = ["ELCOM", ...peers].map(id => ({ id }));
  const edges = peers.map(target => ({ source: "ELCOM", target }));
  edges.push({ source: "Datanova", target: "Smartek" });
  const p = defaultGraphPositions(nodes, edges, "ELCOM");
  const a = p.get("Datanova"), b = p.get("Smartek");
  const distance = Math.abs(a.x*b.y-a.y*b.x)/Math.hypot(b.x-a.x,b.y-a.y);
  assert.ok(distance > 150, "peer edge must not pass through the central node");
  const cross = (a,b,c) => (b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x);
  for (const id of peers.filter(id => !["Datanova", "Smartek"].includes(id))) {
    const c = p.get("ELCOM"), d = p.get(id);
    assert.equal(cross(a,b,c)*cross(a,b,d) < 0 && cross(c,d,a)*cross(c,d,b) < 0, false, id);
  }
  assert.deepEqual(defaultGraphPositions([...nodes].reverse(), [...edges].reverse(), "ELCOM"), p);
  assert.equal(p.size, nodes.length);
});

test("contract fixtures: Company, Person, Event, parallel temporal edges and bounded expansion", async () => {
  const graph = await fake().graph(query);
  assert.deepEqual(new Set(graph.nodes.map(n => n.type)), new Set(["Company", "Person", "Event"]));
  assert.equal(graph.edges.filter(e => e.type === "HAS_SUBSIDIARY").length, 2);
  let visible = getVisibleGraph(graph, query.entity_id, [query.entity_id]);
  assert.equal(visible.nodes.some(n => n.type === "Event"), false);
  assert.equal(canExpand(graph, visible, "fixture:person"), true);
  visible = getVisibleGraph(graph, query.entity_id, ["fixture:person", query.entity_id]);
  assert.equal(visible.nodes.find(n => n.type === "Event").id, "fixture:event");
  assert.equal(canExpand(graph, visible, "fixture:event"), false);
});

test("API uses GET, bearer token and exact version/filter parameters", async () => {
  const saved = globalThis.localStorage;
  globalThis.localStorage = { getItem: () => JSON.stringify({ token: "test-access" }) };
  try {
    const graph = await fake().graph({...query, relation_type: ["HAS_SUBSIDIARY"], from: "2024-01-01", to: "2025-12-31"});
    const calls = [];
    const api = createGraphApi({ baseUrl: "http://backend", fetchImpl: async (url, options) => {
      calls.push({url, options}); return {ok: true, status: 200, json: async () => graph};
    }});
    const q = {...query, relation_type: ["HAS_SUBSIDIARY"], from: "2024-01-01", to: "2025-12-31"};
    assert.deepEqual(await api.graph(q), graph);
    const {url, options} = calls[0], params = new URL(url).searchParams;
    assert.equal(new URL(url).pathname, "/api/graph/neighborhood");
    assert.equal(params.get("graph_version_id"), fixtureVersion);
    assert.equal(params.get("entity_id"), query.entity_id);
    assert.deepEqual(params.getAll("relation_type"), ["HAS_SUBSIDIARY"]);
    assert.equal(params.get("from"), q.from); assert.equal(params.get("to"), q.to);
    assert.equal(options.headers.Authorization, "Bearer test-access");
    assert.equal(options.method || "GET", "GET");
    assert.equal(options.cache, "no-store");
  } finally { globalThis.localStorage = saved; }
});

test("relation detail preserves extraction, review, time, exact quotes and original locator", async () => {
  const g = await fake().graph(query), e = g.edges[0];
  const detail = await fake().relation(e.id, fixtureVersion, e);
  assert.deepEqual(detail, fixtureRelation(e.id));
  assert.equal(detail.relation.extraction.relation_id, e.id);
  assert.deepEqual(detail.evidence[0], fixtureEvidence[0]);
  let requestUrl;
  const api = createGraphApi({fetchImpl: async url => {
    requestUrl = url; return {ok: true, status: 200, json: async () => detail};
  }});
  assert.deepEqual(await api.relation(e.id, fixtureVersion, e), detail);
  assert.ok(requestUrl.includes("fixture%3Asubsidiary-2024"));
  assert.equal(new URL(requestUrl, "http://local").searchParams.get("graph_version_id"), fixtureVersion);
});

test("mismatched version/root/filter, disconnected data and stale detail are rejected", async () => {
  const graph = await fake().graph(query);
  for (const mutate of [
    g => g.meta.graph_version_id = "wrong", g => g.meta.status = "BUILDING",
    g => g.meta.root_id = "wrong", g => g.meta.hops = 1,
    g => g.meta.filters.from = "2020-01-01", g => g.edges[0].review.status = "REJECTED",
    g => g.edges[0].source = "missing", g => g.nodes.push({id: "outside", type: "Company", label: "Outside"}),
  ]) { const bad = structuredClone(graph); mutate(bad); assert.throws(() => validateGraph(bad, query)); }
  const detail = fixtureRelation(graph.edges[0].id);
  assert.throws(() => validateRelation(detail, "other-version", detail.relation.id, graph.edges[0]));
  const changed = structuredClone(detail); changed.relation.temporal.as_of = "2026-01-01";
  assert.throws(() => validateRelation(changed, fixtureVersion, changed.relation.id, graph.edges[0]));
});

test("month snapshots and interval ends overlap day filters, including leap February", async () => {
  const original = await fake().graph(query);
  for (const temporal of [
    { as_of: "2024-02", valid_from: null, valid_to: null },
    { as_of: null, valid_from: "2024-01", valid_to: "2024-02" },
  ]) {
    for (const [from, to, matches] of [
      ["2024-02-29", "2024-02-29", true],
      ["2024-03-01", null, false],
      [null, "2023-12-31", false],
    ]) {
      const graph = structuredClone(original);
      graph.edges.forEach(edge => { edge.temporal = { ...temporal }; });
      graph.meta.filters = { relation_type: [], from, to };
      const filtered = { ...query, from, to };
      if (matches) {
        assert.equal(validateGraph(graph, filtered), graph);
        assert.deepEqual(graph.edges[0].temporal, temporal);
      } else assert.throws(() => validateGraph(graph, filtered));
    }
  }
  const graph = structuredClone(original);
  graph.edges.forEach(edge => { edge.temporal = { as_of: "2023-02", valid_from: null, valid_to: null }; });
  graph.meta.filters = { relation_type: [], from: "2023-03-01", to: null };
  assert.throws(() => validateGraph(graph, { ...query, from: "2023-03-01" }));
});

test("PDF opens at supplied page; News preserves URL and original locator, unavailable never gets a link", async () => {
  assert.equal(evidenceLink(fixtureEvidence[0]), "https://example.com/report.pdf#page=12");
  const news = structuredClone(fixtureEvidence[1]);
  const original = structuredClone(news);
  assert.equal(evidenceLink(news), "https://example.com/article");
  assert.deepEqual(news, original);
  news.open.url = "javascript:alert(1)"; assert.equal(evidenceLink(news), null);
  const data = await fake("source-unavailable").relation("fixture:role", fixtureVersion);
  assert.equal(evidenceLink(data.evidence[0]), null);
  assert.ok(data.evidence[0].quote); assert.ok(data.evidence[0].locator);
});

test("all structured API failures propagate without a mock fallback", async () => {
  for (const [status, code] of [[401, ""], [403, ""], [404, "ENTITY_NOT_FOUND"], [404, "RELATION_NOT_FOUND"],
    [404, "GRAPH_VERSION_NOT_FOUND"], [409, "GRAPH_VERSION_NOT_READY"], [503, "GRAPH_UNAVAILABLE"], [504, "GRAPH_TIMEOUT"]]) {
    const api = createGraphApi({fetchImpl: async () => ({ok: false, status, json: async () => ({detail: {code, message: "Backend error"}})})});
    await assert.rejects(api.graph(query), e => e.status === status && e.code === code && e.message === "Backend error");
  }
  await assert.rejects(createGraphApi({fetchImpl: async () => {throw new TypeError("network");}}).versions(), /Không kết nối/);
  await assert.rejects(createGraphApi({fetchImpl: async () => ({ok: true, status: 200, json: async () => {throw new Error("html");}})}).versions(), /không hợp lệ/);
});

test("empty and truncated states, exact entity search and version selection", async () => {
  const empty = await fake("empty").graph(query);
  assert.equal(empty.nodes.length, 1); assert.deepEqual(empty.edges, []);
  assert.equal((await fake("truncated").graph(query)).meta.truncated, true);
  const limited = await fake().graph({...query, limit: 1});
  assert.equal(limited.meta.truncated, true); assert.equal(limited.edges.length, 1);
  const versions = await fake().versions(); assert.equal(versions.versions.length, 2);
  const people = await fake().entities({graph_version_id: "fixture:news", q: "mẫu", type: "Person"});
  assert.equal(people.meta.graph_version_id, "fixture:news");
  assert.equal(people.items.length, 1); assert.equal(people.items[0].type, "Person");
});

test("entity dropdown can load a version without a keyword and filter by type", async () => {
  const companies = await fake().entities({graph_version_id: fixtureVersion, q: "", type: "Company", limit: 50});
  assert.equal(companies.items.length, 2);
  assert.ok(companies.items.every(n => n.type === "Company"));
  assert.equal(companies.meta.graph_version_id, fixtureVersion);
  let request;
  const api = createGraphApi({fetchImpl: async url => { request = new URL(url, "http://local");
    return {ok: true, status: 200, json: async () => companies};
  }});
  await api.entities({graph_version_id: fixtureVersion, q: "", type: "Company", limit: 50});
  assert.equal(request.searchParams.get("graph_version_id"), fixtureVersion);
  assert.equal(request.searchParams.has("q"), false);
});

test("abort and timeout do not return data", async () => {
  const controller = new AbortController();
  const loading = fake("loading").graph(query, {signal: controller.signal});
  controller.abort(); await assert.rejects(loading, {name: "AbortError"});
  const api = createGraphApi({timeoutMs: 5, fetchImpl: async (url, {signal}) => new Promise((resolve, reject) =>
    signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError"))))});
  await assert.rejects(api.versions(), e => e.code === "GRAPH_TIMEOUT");
});


test('node clicks toggle branches and clear hidden descendant expansions without changing source data',async()=>{
  const {toggleExpandedNode,getVisibleGraph}=await import('./graphModel.js');
  const graph={nodes:['c','p','e','s'].map(id=>({id})),edges:[{source:'c',target:'p'},{source:'p',target:'e'},{source:'c',target:'s'}]};
  let opened=['c'];
  opened=toggleExpandedNode(graph,'c',opened,'p');
  assert.equal(getVisibleGraph(graph,'c',opened).nodes.length,4);
  opened=toggleExpandedNode(graph,'c',opened,'p');
  assert.equal(getVisibleGraph(graph,'c',opened).nodes.length,3);
  opened=toggleExpandedNode(graph,'c',opened,'c');
  assert.deepEqual(getVisibleGraph(graph,'c',opened).nodes.map(n=>n.id),['c']);
  opened=toggleExpandedNode(graph,'c',opened,'c');
  assert.equal(getVisibleGraph(graph,'c',opened).nodes.length,3);
  assert.equal(graph.nodes.length,4);assert.equal(graph.edges.length,3);
});
