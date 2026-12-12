import { useEffect, useMemo, useRef, useState } from "react";
import { Building2, Check, ChevronDown, Filter, Info, List, Network, RefreshCw } from "lucide-react";
import { useNavigate, useSearchParams, useAuth } from "../../app/router.jsx";
import { Button, Drawer, ErrorState, Select, Skeleton } from "../../shared/ui/index.js";
import DeskHeader from "../../shared/ui/DeskHeader.jsx";
import UserShell from "../../shared/ui/UserShell.jsx";
import { staleFirst } from "../../shared/api/responseCache.js";
import { getCompanyCatalog } from "../companies/financials.js";
import { createGraphApi } from "./api.js";
import GraphCanvas from "./GraphCanvas.jsx";
import BranchExplorer from "./BranchExplorer.jsx";
import GraphLegend, { GraphMarker } from "./GraphLegend.jsx";
import { canExpand, evidenceLink, getVisibleGraph, expandForRelation, toggleExpandedNode, RELATION_TYPES, SOURCE_RELATION_TYPES, watchGraphUpdates } from "./graphModel.js";
import { graphNodeType, nodeTypes } from "./graphTypes.js";
import { defaultVersion, displayDate, entityNames, relationNames, relationLabel } from './graphPresentation.js';
import { TOPICS, sourceShortcuts, projectCompanies, discoverCompanies, matchingCompanies, preferredCandidate, sourceLabel, matchingEdges, topicGraph, relationSentence } from './graphDiscovery.js';
import { graphCompanyLogo, graphImages } from './graphImages.js';
import './graphUsability.css';

const unknown = "Chưa có thông tin";
function useRequest(load, key, enabled = true, refresh = 0) {
  const latest = useRef(load); latest.current = load;
  const [state, setState] = useState({ key: null, loading: false, data: null, error: null });
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    setState(previous => ({ key, loading: !(previous.key === key && previous.data), data: previous.key === key ? previous.data : null, error: null }));
    Promise.resolve().then(() => staleFirst(`graph/${key}`, () => latest.current(controller.signal), data => {
      if (!controller.signal.aborted) setState({ key, loading: false, data, error: null });
    })).catch(error => {
      if (!controller.signal.aborted) setState(previous=>({ key, loading: false, data: previous.key===key && ![401,403].includes(error.status) ? previous.data : null, error }));
    });
    return () => controller.abort();
  }, [key, enabled, refresh]);
  return enabled && state.key === key ? state : { loading: enabled, data: null, error: null };
}
function Evidence({ item }) {
  const url = evidenceLink(item);
  const pdf = item.open?.kind === "PDF_PAGE" && item.doc_type !== "NEWS";
  return <article className="min-w-0 space-y-3 rounded-lg border border-slate-200 p-3">
    <h3 className="break-words font-semibold">{item.title || item.document_id}</h3>
    <p>{{NEWS:'Bài viết',ANNUAL_REPORT:'Báo cáo thường niên',BCTN:'Báo cáo thường niên'}[item.doc_type] || item.doc_type || "Nguồn"}{pdf && item.open.page != null ? ` · Trang ${item.open.page}` : ""}</p>
    <blockquote className="whitespace-pre-wrap break-words border-l-2 border-blue-300 pl-3">{item.quote}</blockquote>
    <details><summary className="cursor-pointer py-2">Mã tài liệu và vị trí đối chiếu</summary><dl className="space-y-2 break-all">
      <div><dt className="font-semibold">Document ID</dt><dd>{item.document_id}</dd></div>
      <div><dt className="font-semibold">Document version</dt><dd>{item.document_version || unknown}</dd></div>
      <div><dt className="font-semibold">Chunk ID</dt><dd>{item.chunk_id}</dd></div>
      {item.open?.reason && <div><dt className="font-semibold">Mã trạng thái đường dẫn</dt><dd>{item.open.reason}</dd></div>}
    </dl>
    <details><summary className="min-h-11 cursor-pointer py-3">Locator gốc</summary>
      <pre className="max-w-full whitespace-pre-wrap break-all rounded bg-slate-50 p-2">{JSON.stringify(item.locator, null, 2)}</pre>
    </details>
    </details>
    {url ? <><a href={url} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-11 items-center text-blue-700 underline">Mở nguồn gốc</a>
      <p className="text-slate-500">Nguồn ngoài có thể yêu cầu quyền truy cập. Đoạn trích và locator được giữ để đối chiếu.</p></> :
      <p role="status" className="text-amber-800">Chưa có đường dẫn nguồn mở được. Đoạn trích và vị trí gốc vẫn được giữ lại để đối chiếu.</p>}
  </article>;
}

export default function GraphPage() {
  const navigate = useNavigate(), { logout } = useAuth();
  const [params, setParams] = useSearchParams();
  const search = params.toString();
  const version = params.get("graph_version_id") || "", rootId = params.get("entity_id") || "";
  const relationId = params.get("relation_id") || "";
  const companySearch = params.get("company") || "";
  const api = useMemo(() => createGraphApi(), []);
  const [retry, setRetry] = useState(0), [searchTask, setSearchTask] = useState(null);
  const [searchText, setSearchText] = useState(params.get("company") || "");
  const [entityType, setEntityType] = useState("");
  const [companyInput,setCompanyInput] = useState(companySearch);
  const [catalogQuery,setCatalogQuery] = useState(companySearch);
  const [pendingCompanyKey,setPendingCompanyKey] = useState('');
  const companyPicker = useRef(null);
  const [catalogRetry,setCatalogRetry] = useState(0);
  const viewPreference=useRef(false);
  const [view,setView] = useState(()=>window.matchMedia('(max-width: 760px)').matches?'list':'map'), [topic,setTopic] = useState('all');
  useEffect(()=>{
    const media=window.matchMedia('(max-width: 760px)');
    const update=()=>{if(!viewPreference.current)setView(media.matches?'list':'map');};
    media.addEventListener('change',update);
    return()=>media.removeEventListener('change',update);
  },[]);
  const [selectedNodeId, setSelectedNodeId] = useState(null);
  const [expandedNodes,setExpandedNodes] = useState([rootId]);
  const [viewReset, setViewReset] = useState(0);
  const [frameVersion, setFrameVersion] = useState(0);
  const [notice, setNotice] = useState(""), [filterError, setFilterError] = useState("");
  const [draft, setDraft] = useState({ type: "", from: "", to: "", hops: "2", limit: "50" });
  const query = {
    graph_version_id: version, entity_id: rootId, hops: Number(params.get("hops") || 2),
    limit: Number(params.get("limit") || 50), relation_type: params.getAll("relation_type"),
    from: params.get("from") || null, to: params.get("to") || null,
  };
  const validQuery = [1, 2].includes(query.hops) && Number.isInteger(query.limit) && query.limit >= 1 && query.limit <= 100 &&
    query.relation_type.every(t => RELATION_TYPES.includes(t)) &&
    [query.from, query.to].every(d => !d || (/^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0, 10) === d)) &&
    !(query.from && query.to && query.from > query.to);
  const graphKey = JSON.stringify([query]);
  const versions = useRequest(signal => api.versions({ signal }), "versions", true, retry);
  const companyDirectory = useRequest(() => getCompanyCatalog(), "company-directory", true, retry);
  const companyNames = useMemo(() => new Map((companyDirectory.data || []).map(company => [company.id, company.name])), [companyDirectory.data]);
  function companyDisplayName(company) {
    const names = [companyNames.get(company.ticker), company.label, ...company.candidates.map(candidate => candidate.node.label)];
    return names.find(name => name && name.trim().toUpperCase() !== company.ticker) || 'Chưa có tên đầy đủ';
  }
  const catalog = useRequest(signal=>discoverCompanies(api,versions.data.versions,signal,catalogQuery),
    JSON.stringify([catalogQuery,versions.data?.versions.map(v=>v.graph_version_id)]),Boolean(versions.data),catalogRetry);
  useEffect(() => watchGraphUpdates(() => setRetry(n => n + 1)), []);
  const activeSearch = searchTask?.version === version ? searchTask.q : companySearch.trim();
  const results = useRequest(signal => api.entities({ graph_version_id: version, q: activeSearch, type: entityType || null, limit: 50 }, { signal }),
    JSON.stringify([version, activeSearch, entityType, searchTask?.nonce]), Boolean(version), retry);
  const graphRequest = useRequest(signal => api.graph(query, { signal }), graphKey, Boolean(version && rootId && validQuery), retry);
  const graph = graphRequest.data;
  const selectedEdge = graph?.edges.find(e => e.id === relationId);
  const detailKey = JSON.stringify([graphKey, relationId]);
  const detail = useRequest(signal => api.relation(relationId, version, selectedEdge, { signal }), detailKey, Boolean(selectedEdge), retry);
  const scoped = useMemo(()=>graph?topicGraph(graph,rootId,topic):null,[graph,rootId,topic]);
  const listedEdges = useMemo(()=>graph?matchingEdges(graph,topic):[],[graph,topic]);
  const visible = useMemo(() => scoped ? getVisibleGraph(scoped, rootId, topic==='all'?expandedNodes:scoped.nodes.map(n=>n.id)) : null, [scoped, rootId,topic,expandedNodes]);
  const chosenNode = visible?.nodes.find(node => node.id === selectedNodeId);
  const activeNodeId = chosenNode?.id || rootId;
  const focusedNodeId = relationId ? null : chosenNode?.id;
  const selectedNode = graph?.nodes.find(node => node.id === activeNodeId);
  const scopedImages = useMemo(() => scoped ? graphImages(scoped.nodes, scoped.edges) : new Map(), [scoped]);
  const selectedNodeImage = selectedNode ? scopedImages.get(selectedNode.id) : null;
  function change(values, clearSelection = true) {
    setParams(previous => {
      const next = new URLSearchParams(previous);
      if (clearSelection) next.delete("relation_id");
      for (const [key, value] of Object.entries(values)) {
        next.delete(key);
        for (const v of Array.isArray(value) ? value : [value]) if (v !== null && v !== undefined && v !== "") next.append(key, String(v));
      }
      return next;
    });
    setNotice("");
  }
  useEffect(() => {
    if (!version && !relationId && versions.data?.versions.length) {
      const initial = defaultVersion(versions.data.versions);
      if (!initial) return;
      setParams(previous => {
        if (previous.get("graph_version_id")) return previous;
        const next = new URLSearchParams(previous);
        next.set("graph_version_id", initial);
        return next;
      }, { replace: true });
    }
  }, [versions.data, version, relationId, setParams]);
  useEffect(() => {
    const p = new URLSearchParams(search);
    setDraft({ type: p.get("relation_type") || "", from: p.get("from") || "", to: p.get("to") || "", hops: p.get("hops") || "2", limit: p.get("limit") || "50" });
    setFilterError("");
  }, [search]);
  useEffect(() => { setSelectedNodeId(null); setNotice(""); }, [graphKey, rootId]);
  useEffect(()=>{setTopic('all');setExpandedNodes([rootId]);},[rootId,version]);
  useEffect(()=>{
    if(graph && relationId)setExpandedNodes(ids=>expandForRelation(graph,rootId,ids,relationId));
  },[graph,rootId,relationId]);
  function selectNode(id){
    setSelectedNodeId(id);
    if (relationId) change({relation_id:null},false);
  }
  useEffect(()=>{
    if(relationId && graph && !matchingEdges(graph,topic).some(e=>e.id===relationId))setTopic('all');
  },[relationId,graph,topic]);
  useEffect(() => { setSearchText(companySearch); setSearchTask(null); }, [version, companySearch]);
  const authError = [versions.error, catalog.error, results.error, graphRequest.error, detail.error].find(e => e?.status === 401 || e?.status === 403);
  useEffect(() => {
    if (authError) void logout().then(() => navigate("/login", { state: { from: { pathname: "/graph", search: "?" + search } } }));
  }, [authError, logout, navigate, search]);
  useEffect(() => {
    if (detail.error?.code === "RELATION_NOT_FOUND") {
      setNotice(detail.error.message);
      setParams(previous => { const next = new URLSearchParams(previous); next.delete("relation_id"); return next; }, { replace: true });
    }
  }, [detail.error, setParams]);
  function findEntity(event) {
    event.preventDefault();
    setSearchTask({ version, q: searchText.trim(), nonce: Date.now() });
  }
  function applyFilters(event) {
    event.preventDefault();
    if (draft.from && draft.to && draft.from > draft.to) { setFilterError("Ngày bắt đầu phải trước hoặc bằng ngày kết thúc."); return; }
    change({ relation_type: draft.type ? [draft.type] : [], from: draft.from, to: draft.to, hops: draft.hops, limit: draft.limit });
  }
  const versionOptions = versions.data?.versions.map((v,i) => ({ value: v.graph_version_id, label: sourceLabel(v,i) })) || [];
  if (!versionOptions.some(v => v.value === version)) versionOptions.unshift({ value: version, label: version || "Chọn phiên graph" });
  const relation = detail.data?.relation;
  const sourceVersion = versions.data?.versions.find(v => v.graph_version_id === version)?.serving_scope === "SOURCE_DOCUMENT_ASSERTIONS";
  const availableTypes = sourceVersion ? SOURCE_RELATION_TYPES : RELATION_TYPES.filter(t => !["FORMER_ROLE", "RESIGNS", "REQUESTS_RESIGNATION"].includes(t));
  const entityOptions = [{ value: "", label: "Chọn thực thể để xem đồ thị" }, ...(results.data?.items || []).map(n => ({
    value: n.id, label: `${n.label} · ${entityNames[n.type]}${n.relation_count != null ? ` · ${n.relation_count} quan hệ` : ""}`,
  }))];
  if (rootId && !entityOptions.some(o => o.value === rootId)) entityOptions.push({ value: rootId, label: graph?.nodes.find(n => n.id === rootId)?.label || rootId });
  const discoveredCompanies = catalog.data?.companies || [];
  const companies = projectCompanies(discoveredCompanies);
  const filteredCompanies = catalogQuery && companyInput.trim()===catalogQuery ? companies : matchingCompanies(companies,companyInput);
  const pendingCompany = companies.find(c=>c.key===pendingCompanyKey);
  const root = graph?.nodes.find(n=>n.id===rootId);
  const rootLogo = root?.type === 'Company' ? graphCompanyLogo(root) : null;
  const selectedCompany = companies.find(c=>c.candidates.some(x=>x.node.id===rootId && x.version.graph_version_id===version)) || companies.find(c=>c.ticker===companySearch);
  const showBranches = selectedCompany && root?.type === "Company" && topic === "all" && !relationId;
  const selectedRelations = listedEdges.filter(edge => edge.source === activeNodeId || edge.target === activeNodeId);
  const branchOpen = expandedNodes.includes(activeNodeId);
  const canToggleBranch = topic === "all" && focusedNodeId && (branchOpen || canExpand(scoped, visible, activeNodeId));
  function refresh() {
    setCatalogRetry(n => n + 1);
    setRetry(n => n + 1);
  }
  function chooseCandidate(candidate){
    const picker = companyPicker.current;
    if (picker?.open) {
      const returnFocus = picker.contains(document.activeElement);
      picker.open = false;
      if (returnFocus) picker.querySelector('summary')?.focus();
    }
    setPendingCompanyKey('');
    change({graph_version_id:candidate.version.graph_version_id,entity_id:candidate.node.id,company:candidate.node.ticker || null,relation_type:[],from:null,to:null});
  }
  function chooseCompany(company){
    const chosen = preferredCandidate(company,version) || company.candidates[0];
    if(chosen)chooseCandidate(chosen); else setPendingCompanyKey(company.key);
  }
  useEffect(()=>{
    if(rootId || relationId || !companySearch || !catalog.data || pendingCompanyKey)return;
    const exact=companies.filter(c=>c.ticker===companySearch.trim().toUpperCase());
    if(exact.length===1){
      const current=exact[0].candidates.find(c=>c.version.graph_version_id===version);
      if(current)chooseCandidate(current); else if(!version)chooseCompany(exact[0]); else setPendingCompanyKey(exact[0].key);
    }
  },[catalog.data,companySearch,version,rootId,relationId,pendingCompanyKey]);
  function chooseTopic(id){setTopic(id);setSelectedNodeId(null);change({relation_id:null},false);}
  function selectView(next){viewPreference.current=true;setView(next);}
  async function selectRelation(id){
    if(document.fullscreenElement)await document.exitFullscreen().catch(()=>{});
    change({relation_id:id},false);
  }
  return <UserShell activeId="graph" className="graph-guide">
    <DeskHeader title="Đồ thị tri thức" section="Tri thức" description="Khám phá doanh nghiệp, nhân sự, sự kiện và bằng chứng của các mối quan hệ.">
      <Button variant="secondary" onClick={refresh}><RefreshCw size={15} aria-hidden="true"/>Làm mới</Button>
    </DeskHeader>
    <main className="gg-main">
      <div className="gg-controls" data-initial={!rootId}>
      <details ref={companyPicker} className="fm-card gg-company-section" open={!rootId || Boolean(pendingCompanyKey)}><summary><Building2 size={17} aria-hidden="true"/><span>{rootId?`Doanh nghiệp · ${selectedCompany?.ticker || root?.label || "Đang xem"}`:"Chọn doanh nghiệp"}</span><ChevronDown size={15} aria-hidden="true"/></summary><div className="gg-control-panel">
        <form className="gg-company-search-form" onSubmit={e=>{e.preventDefault();setCatalogQuery(companyInput.trim());setCatalogRetry(n=>n+1);}}><label className="gg-company-search">Tìm doanh nghiệp trong phạm vi dữ liệu<input value={companyInput} onChange={e=>setCompanyInput(e.target.value)} placeholder="Nhập tên doanh nghiệp hoặc mã cổ phiếu" aria-label="Tìm doanh nghiệp"/></label><Button type="submit" disabled={catalog.loading || versions.loading}>Tìm doanh nghiệp</Button>{catalogQuery && <Button variant="ghost" onClick={()=>{setCompanyInput('');setCatalogQuery('');}}>Hiện toàn bộ</Button>}</form>
        {versions.loading || catalog.loading ? <p role="status">Đang tìm các doanh nghiệp có quan hệ đã công bố…</p> : versions.error || catalog.error ? <ErrorState message={(versions.error || catalog.error).message} onRetry={refresh}/> : <>
          <p className="gg-scope-note">Chọn doanh nghiệp để khám phá các quan hệ và nguồn bằng chứng.</p><div className="gg-company-grid gg-entity-grid">{filteredCompanies.map(company=>{
            const name = companyDisplayName(company), selected = selectedCompany?.key===company.key;
            const logo = graphCompanyLogo(company);
            return <button key={company.key} type="button" aria-label={`${company.ticker || company.label} · ${name}`} aria-pressed={selected} onClick={()=>chooseCompany(company)}>
              <span className="gg-company-icon" aria-hidden="true">{logo ? <img className="gg-company-logo" src={logo} alt="" /> : <Building2 size={20}/>}</span>
              <span className="gg-company-copy"><strong>{company.ticker || company.label}</strong><span className="gg-company-name" title={name}>{name}</span></span>
              {selected && <Check className="gg-company-check" size={15} aria-hidden="true"/>}
            </button>;
          })}</div>
          {!filteredCompanies.length && <p role="status">{companies.length?'Không tìm thấy doanh nghiệp khớp từ khóa. Thử tên khác hoặc dùng tìm kiếm nâng cao.':'Chưa tìm thấy doanh nghiệp có dữ liệu được công bố. Kiểm tra nguồn hoặc thử lại sau.'}</p>}
          {(catalog.data?.truncated || catalog.data?.errors.length>0) && <p className="gg-warning">Danh sách hiện chưa đầy đủ{catalog.data.errors.length>0?' vì có nguồn chưa tải được':''}. Dùng tìm kiếm nâng cao hoặc thử làm mới.</p>}
        </>}
        {pendingCompany && <div className="gg-source-choice" role="region" aria-label="Chọn nguồn cho doanh nghiệp"><h3>Chọn nguồn để xem {pendingCompany.ticker || pendingCompany.label}</h3><p>Có nhiều bản dữ liệu và chưa đủ ngày công bố để tự chọn bản mới nhất. Các bản được giữ riêng để không trộn nguồn.</p><div className="gg-company-grid">{pendingCompany.candidates.map(c=><button key={c.version.graph_version_id+':'+c.node.id} onClick={()=>chooseCandidate(c)}><strong>{sourceLabel(c.version,c.index)}</strong><span>{c.node.label}</span><small>{c.node.relation_count!=null?`${c.node.relation_count} liên hệ trong nguồn này`:'Xem các liên hệ trong nguồn này'}</small></button>)}</div><button type="button" className="gg-link-button" onClick={()=>setPendingCompanyKey('')}>Hủy chọn nguồn</button></div>}
      </div></details>
      <details className="fm-card gg-advanced"><summary><Filter size={16} aria-hidden="true"/>Bộ lọc & nguồn<ChevronDown size={15} aria-hidden="true"/></summary><div className="gg-control-panel"><p>Chỉ cần phần này khi muốn chọn nguồn khác, tìm riêng một người/sự kiện hoặc giới hạn thời gian.</p>
        <Select label="Nguồn dữ liệu" options={versionOptions} value={version} disabled={versions.loading} onChange={e=>change({graph_version_id:e.target.value,entity_id:null,relation_type:[]})}/>
        {relationId && !version && <p role="alert">Liên kết thiếu phiên dữ liệu. Hãy chọn đúng nguồn trước khi mở quan hệ.</p>}
        <form onSubmit={findEntity} className="gg-filter-grid"><label>Tìm người, tổ chức hoặc sự kiện<input value={searchText} maxLength={100} onChange={e=>setSearchText(e.target.value)}/></label><Select label="Loại đối tượng" value={entityType} onChange={e=>setEntityType(e.target.value)} options={[{value:'',label:'Tất cả'},...nodeTypes.map(t=>({value:t.type,label:t.label}))]}/><Button type="submit" disabled={!version || results.loading}>Tìm trong nguồn</Button></form>
        {results.error && <ErrorState message={results.error.message} onRetry={()=>setRetry(n=>n+1)}/>}
        {results.loading && <p role="status">Đang tìm đối tượng…</p>}
        {results.data && <><Select label="Kết quả trong nguồn đã chọn" options={entityOptions} value={rootId} onChange={e=>change({entity_id:e.target.value})}/>{!results.data.items.length && <p>Chưa có đối tượng khớp từ khóa trong nguồn này.</p>}{results.data.truncated && <p>Còn kết quả khác. Nhập tên cụ thể hơn để thu hẹp.</p>}</>}
        <form onSubmit={applyFilters} className="gg-filter-grid"><Select label="Loại quan hệ" options={[{value:'',label:'Tất cả'},...availableTypes.map(value=>({value,label:relationNames[value] || value}))]} value={draft.type} onChange={e=>setDraft(d=>({...d,type:e.target.value}))}/><label>Từ ngày<input type="date" value={draft.from} onChange={e=>setDraft(d=>({...d,from:e.target.value}))}/></label><label>Đến ngày<input type="date" value={draft.to} onChange={e=>setDraft(d=>({...d,to:e.target.value}))}/></label><Select label="Phạm vi kết nối" options={[{value:'1',label:'Quan hệ trực tiếp'},{value:'2',label:'Thêm một cấp liên quan'}]} value={draft.hops} onChange={e=>setDraft(d=>({...d,hops:e.target.value}))}/><label>Số đường liên hệ tối đa<input type="number" min="1" max="100" required value={draft.limit} onChange={e=>setDraft(d=>({...d,limit:e.target.value}))}/></label><Button type="submit" disabled={!rootId}>Áp dụng bộ lọc</Button>{filterError && <p role="alert">{filterError}</p>}</form>
        {graph && <dl className="gg-technical"><dt>Mã phiên graph</dt><dd>{graph.meta.graph_version_id}</dd><dt>Phiên tài liệu / chỉ mục</dt><dd>{graph.meta.corpus_id || unknown} / {graph.meta.index_version_id || unknown}</dd><dt>Mã đối tượng</dt><dd>{rootId}</dd></dl>}
      </div></details>
      </div>
      {graphRequest.error && graph && <p role="alert" className="gg-warning">Chưa cập nhật được dữ liệu: {graphRequest.error.message} Sơ đồ đã tải vẫn được giữ nguyên. <button type="button" onClick={()=>setRetry(n=>n+1)}>Thử cập nhật lại</button></p>}
      {notice && <p role="alert" className="gg-warning">{notice}</p>}
      {!validQuery ? <ErrorState message="Bộ lọc trong liên kết không hợp lệ. Hãy chỉnh trong phần nâng cao: 1–2 cấp kết nối, giới hạn 1–100 và khoảng ngày hợp lệ."/> : graphRequest.loading ? <Skeleton rows={5}/> : graphRequest.error && !graph ? <ErrorState message={graphRequest.error.message} onRetry={()=>setRetry(n=>n+1)}/> : !graph ? <section className="fm-card gg-start"><h2>Chọn một doanh nghiệp để xem liên hệ</h2><p>Khám phá các quan hệ được ghi nhận trong tài liệu và mở nguồn để đối chiếu.</p></section> : <section className="fm-card gg-results" aria-labelledby="gg-result-title">
        <header className="gg-result-header"><div className="gg-company-heading"><span className="gg-company-symbol">{rootLogo ? <img className="gg-company-logo" src={rootLogo} alt="" /> : selectedCompany?.ticker || <Building2 size={25} aria-hidden="true"/>}</span><div><h2 id="gg-result-title">{selectedCompany?.ticker || root?.label}</h2><p>{root?.label && root.label!==selectedCompany?.ticker ? root.label : 'Mạng lưới quan hệ doanh nghiệp'}</p></div></div><div className="gg-view-switch" role="group" aria-label="Cách xem kết quả"><Button variant="secondary" aria-pressed={view==='map'} onClick={()=>selectView('map')}><Network size={15} aria-hidden="true"/>Sơ đồ</Button><Button variant="secondary" aria-pressed={view==='list'} onClick={()=>selectView('list')}><List size={15} aria-hidden="true"/>Danh sách</Button></div></header>
        {!selectedCompany && <p role="status" className="gg-warning">Bạn đang xem một đối tượng liên quan qua liên kết cũ, không phải một trong 10 doanh nghiệp chính. Chọn mã doanh nghiệp ở phía trên để xem dữ liệu của công ty mẹ.</p>}
        {(view==='list' || !showBranches) && <details className="gg-topic-options"><summary>Lọc theo nhóm nội dung (tùy chọn)</summary><nav className="gg-topics" aria-label="Nhóm nội dung">{TOPICS.map(t=><button type="button" key={t.id} aria-pressed={topic===t.id} onClick={()=>chooseTopic(t.id)}>{t.label}<span>{matchingEdges(graph,t.id).length}</span></button>)}</nav>
        <p className="gg-scope-note">Các số trên là số quan hệ trong phạm vi đã tải; một quan hệ có thể thuộc nhiều nhóm. Không khẳng định đây là danh sách đầy đủ hoặc tình trạng hiện tại.</p></details>}
        <details className="gg-source-note"><summary><Info size={15} aria-hidden="true"/>{sourceVersion?'Dữ liệu theo tài liệu · Xem phạm vi':'Nguồn & phạm vi dữ liệu'}<ChevronDown size={14} aria-hidden="true"/></summary><div>{showBranches && view==='map' && <p>Sơ đồ tổng hợp các nguồn của doanh nghiệp. Mỗi quan hệ giữ riêng nguồn bằng chứng, không gộp thành thông tin hiện tại.</p>}<p>{sourceLabel(versions.data?.versions.find(v=>v.graph_version_id===version) || {},versions.data?.versions.findIndex(v=>v.graph_version_id===version) || 0)}</p>{sourceVersion && <p>Nhân sự theo từng lần xuất hiện trong tài liệu, chưa gộp danh tính người trùng tên. Năm báo cáo không tự coi là ngày hiệu lực; lọc ngày không trả các quan hệ chưa xác nhận thời điểm.</p>}<p>Quan hệ được ghi nhận trong phạm vi nguồn đã tải, không mặc định phản ánh tình trạng hiện tại.</p></div></details>
        {graph.meta.truncated && <p role="status" className="gg-warning">Kết quả đang được giới hạn. Thu hẹp loại quan hệ hoặc tăng giới hạn trong bộ lọc nâng cao.</p>}
        {relationId && !selectedEdge && <p role="alert" className="gg-warning">Quan hệ trong liên kết không thuộc kết quả này. Không mở một quan hệ hoặc phiên khác thay thế.</p>}
        {!listedEdges.length && view==='list' ? <div className="gg-empty-topic"><h3>Chưa có {TOPICS.find(t=>t.id===topic)?.label.toLowerCase()} trong kết quả này</h3><p>Điều này chỉ nói về nguồn và bộ lọc đang chọn, không có nghĩa doanh nghiệp không có các liên hệ đó.</p><button type="button" className="gg-link-button" onClick={()=>{setTopic('all');change({relation_type:[],from:null,to:null});}}>Bỏ bộ lọc và xem tất cả liên hệ</button></div> : view==='list' ? <div className="gg-table-wrap"><table><caption>Các quan hệ trong nguồn đang chọn · Mở bằng chứng để đối chiếu</caption><thead><tr><th>Thông tin được ghi nhận</th><th>Thời điểm trong nguồn</th><th>Nguồn chứng minh</th></tr></thead><tbody>{listedEdges.map(e=><tr key={e.id}><td>{relationSentence(e,graph.nodes)}</td><td>{displayDate(e.temporal.as_of || e.temporal.valid_from)}{e.attributes?.source_report_year && <small>Năm báo cáo: {e.attributes.source_report_year}</small>}</td><td><button type="button" onClick={()=>change({relation_id:e.id},false)}>Xem bằng chứng <span>({e.evidence_count})</span></button></td></tr>)}</tbody></table></div> : showBranches ? (
          <BranchExplorer key={selectedCompany.key+graphKey} api={api} company={selectedCompany} initialGraph={graph} initialQuery={query} Evidence={Evidence}/>
        ) : <div className="gg-map-layout" data-inspector={Boolean(chosenNode)}>
          <div className="gg-map">
            {!listedEdges.length && <p role="status" className="gg-warning">Nguồn hoặc nhóm đang chọn chưa có quan hệ phù hợp. Có thể thử một nhóm hoặc nguồn khác.</p>}
            <GraphCanvas nodes={scoped.nodes} edges={scoped.edges} visibleNodeIds={visible.nodes.map(n=>n.id)}
              visibleEdgeCount={visible.edges.length}
              rootId={rootId} focusedNodeId={focusedNodeId} selectedEdgeId={selectedEdge?.id} selectedNodeId={chosenNode?.id}
              sourceLinks={sourceShortcuts(selectedCompany,version)} onSourceSelect={chooseCandidate}
              viewKey={`${graphKey}:${topic}:${viewReset}`} onNodeSelect={selectNode} onEdgeSelect={selectRelation}
              frameVersion={frameVersion} onClearSelection={()=>setSelectedNodeId(null)}/>
            <div className="gg-map-footer">
              <GraphLegend />
              <p className="gg-map-instruction">{focusedNodeId ? "Bấm lại trong khung để hiện đủ." : "Bấm tên để xem liên hệ. Bấm đường nối để mở bằng chứng."}</p>
            </div>
            {!focusedNodeId && <Button variant="ghost" onClick={()=>{setSelectedNodeId(null);setExpandedNodes([rootId]);setViewReset(n=>n+1);}}>Đặt lại bố cục</Button>}
          </div>
          <aside className={`gg-selected${chosenNode?'':' gg-selection-picker'}`}>
            <div className="gg-inspector-heading"><h3>{chosenNode?'Chi tiết đối tượng':'Khám phá đối tượng'}</h3></div>
            <Select label="Chọn đối tượng trong sơ đồ" value={chosenNode?.id || ""} onChange={event=>selectNode(event.target.value || null)}
              options={[{value:"",label:"Chọn một đối tượng"},...visible.nodes.map(node=>({value:node.id,label:`${node.label} · ${entityNames[node.type] || node.type}`}))]}/>
            {chosenNode && <div className="gg-inspector-entity" key={selectedNode.id}>
              <span className="gg-inspector-kind"><GraphMarker type={graphNodeType(selectedNode.type)} />{entityNames[selectedNode.type] || selectedNode.type}</span>
              {selectedNodeImage && <img className="gg-inspector-thumb" data-kind={selectedNode.type} src={selectedNodeImage} alt="" loading="lazy" />}
              <strong>{selectedNode.label}</strong>
            </div>}
            {canToggleBranch && <Button variant="secondary" onClick={()=>{
              setExpandedNodes(ids=>toggleExpandedNode(scoped,rootId,ids,activeNodeId));
              setSelectedNodeId(null);
              setFrameVersion(version=>version+1);
            }}>{branchOpen ? "Thu nhánh" : "Mở nhánh"}</Button>}
            {activeNodeId!==rootId && <button type="button" className="gg-fact-row" onClick={()=>change({entity_id:activeNodeId,relation_type:[],from:null,to:null})}>
              Lấy thực thể này làm tâm<small>Tải các liên hệ trong cùng nguồn</small>
            </button>}
            {selectedCompany && !selectedCompany.candidates.some(c=>c.node.id===rootId && c.version.graph_version_id===version) && (
              <button type="button" className="gg-fact-row" onClick={()=>{const c=selectedCompany.candidates.find(c=>c.version.graph_version_id===version);if(c)chooseCandidate(c);}}>Quay về {selectedCompany.ticker}</button>
            )}
            {chosenNode && selectedRelations.map(edge=>{
              const date = edge.temporal.as_of || edge.temporal.valid_from || edge.temporal.valid_to;
              return <button key={edge.id} type="button" className="gg-fact-row" aria-current={selectedEdge?.id===edge.id?true:undefined} onClick={()=>change({relation_id:edge.id},false)}>
                {relationSentence(edge,graph.nodes)}<small>Xem {edge.evidence_count} bằng chứng{date && ` · ${displayDate(date)}`}</small>
              </button>;
            })}
            {chosenNode && !selectedRelations.length && <p>Chọn một đối tượng khác hoặc chuyển sang danh sách để xem các quan hệ trong nguồn.</p>}
          </aside>
        </div>}
      </section>}
    </main>
    <Drawer open={Boolean(selectedEdge)} title="Bằng chứng từ tài liệu" onClose={()=>change({relation_id:null},false)}>
      {detail.loading ? <Skeleton rows={5}/> : detail.error ? <ErrorState message={detail.error.message} onRetry={()=>setRetry(n=>n+1)}/> : relation ? <div className="gg-evidence"><h2>{relationSentence({...relation,source:relation.source.id,target:relation.target.id},[relation.source,relation.target])}</h2><p>Ghi nhận: {displayDate(relation.temporal.as_of || relation.temporal.valid_from)}. Thông tin theo tài liệu, chưa tự xác nhận chức vụ hoặc tình trạng hiện tại.</p>{detail.data.evidence.map((item,i)=><Evidence key={i} item={item}/>)}<details><summary>Thông tin kiểm duyệt và đối chiếu kỹ thuật</summary><dl className="gg-technical">{Object.entries({'Mã quan hệ':relation.id,'Phiên graph':detail.data.meta.graph_version_id,'Loại quan hệ gốc':relation.type,'Trạng thái duyệt':relation.review.status,'Người duyệt':relation.review.reviewer || unknown,'Lúc duyệt':relation.review.reviewed_at || unknown,'Bắt đầu hiệu lực':displayDate(relation.temporal.valid_from),'Kết thúc hiệu lực':displayDate(relation.temporal.valid_to)}).map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl><h3>Dữ liệu trích xuất</h3><pre>{JSON.stringify(relation.extraction,null,2)}</pre><h3>Thuộc tính gốc</h3><pre>{JSON.stringify(relation.attributes,null,2)}</pre></details></div> : null}
    </Drawer>
  </UserShell>;
}
