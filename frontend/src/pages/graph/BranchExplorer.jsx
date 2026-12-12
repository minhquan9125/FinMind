import {useEffect,useMemo,useRef,useState} from 'react';
import GraphNetwork from './GraphNetwork.jsx';
import {Button,Select} from '../../shared/ui/index.js';
import EvidenceDrawer from './EvidenceDrawer.jsx';
import GraphLegend, {GraphMarker} from './GraphLegend.jsx';
import GraphViewport from './GraphViewport.jsx';
import {ArrowUpRight, Building2, CalendarDays, Landmark, Users, X} from 'lucide-react';
import {BRANCHES,projectBranches,focusContext} from './branchModel.js';
import {bundleGraphEdges,combineRelationDetails,displayDate} from './graphPresentation.js';
import {graphNodeType} from './graphTypes.js';
import {relationSentence} from './graphDiscovery.js';
import {graphImages} from './graphImages.js';
export default function BranchExplorer({api,company,initialGraph,initialQuery,Evidence}){
 const network=useRef(null);
 const cache=useRef(new Map()),running=useRef(null),abort=useRef(null),detailAbort=useRef(null);
 const [entries,setEntries]=useState([{graph:initialGraph,query:initialQuery}]);
 const initialBranches=useRef(null);
 if(initialBranches.current===null){
  const first=projectBranches(company.ticker || company.label,[{graph:initialGraph,query:initialQuery}],[]).groups.find(group=>group.total>0);
  initialBranches.current=first?[first.id]:[];
 }
 const [opened,setOpened]=useState(initialBranches.current),[loading,setLoading]=useState(false),[errors,setErrors]=useState([]),[selected,setSelected]=useState(null),[detail,setDetail]=useState(null),[detailError,setDetailError]=useState('');
 const [selectedNode,setSelectedNode]=useState(null);
 const [limits,setLimits]=useState({});
 const pendingBranch=useRef(initialBranches.current[0] || null);
 const projection=useMemo(()=>projectBranches(company.ticker || company.label,entries,opened,limits),[company.ticker,company.label,entries,opened,limits]);
 const projectionRef=useRef(projection);projectionRef.current=projection;
 const focus=useMemo(()=>focusContext(projection,selectedNode),[projection,selectedNode]);
 const bundles=useMemo(()=>bundleGraphEdges(projection.edges),[projection]);
 const focusedNode=focus.selected;
 useEffect(()=>{cache.current.set(initialQuery.graph_version_id+':'+initialQuery.entity_id,{graph:initialGraph,query:initialQuery});void ensureSources();},[]);
 useEffect(()=>()=>{abort.current?.abort();running.current=null;detailAbort.current?.abort();},[]);
 async function ensureSources(){
  if(running.current)return running.current;
  abort.current=new AbortController();const signal=abort.current.signal;
  setLoading(true);setErrors([]);
  running.current=(async()=>{
   const failed=[];
   for(const c of company.candidates){
    const key=c.version.graph_version_id+':'+c.node.id;if(cache.current.has(key))continue;
    const query={...initialQuery,graph_version_id:c.version.graph_version_id,entity_id:c.node.id};
    try{
     const graph=await api.graph(query,{signal});if(signal.aborted)return;
     cache.current.set(key,{graph,query});
     setEntries([...cache.current.values()]);
    }
    catch(e){if(signal.aborted)return;failed.push(e.message);}
   }
   if(!signal.aborted){setErrors(failed);setLoading(false);}running.current=null;
  })();return running.current;
 }
 function frameGraph(){network.current?.frame();}
 function zoom(factor){network.current?.zoom(factor);}
 function clearFocus(){
  setSelectedNode(null);
 }
 function toggle(id){
  pendingBranch.current=id;
  if(!focus.group || focus.group.id===id)clearFocus();
  setOpened(old=>old.includes(id)?old.filter(x=>x!==id):[...old,id]);
  void ensureSources();
 }
 function toggleAll(){
  clearFocus();
  pendingBranch.current='all';
  setOpened(old=>old.length?[]:BRANCHES.map(branch=>branch.id));
  void ensureSources();
 }
 async function evidence(id){
  const facts=projectionRef.current.facts;
  const fact=facts.get(id);if(!fact)return;
  const group=bundles.byId.get(id);
  const records=group?.[0]?.personnelClaim ? group.map(edge=>facts.get(edge.id)) : [fact];
  if(document.fullscreenElement)await document.exitFullscreen().catch(()=>{});
  detailAbort.current?.abort();const controller=new AbortController();detailAbort.current=controller;
  setSelected(fact);setDetail(null);setDetailError('');
  const results=await Promise.allSettled(records.map(record=>api.relation(record.edge.id,record.version,record.edge,{signal:controller.signal})));
  if(controller.signal.aborted)return;
  const loaded=results.filter(result=>result.status==='fulfilled').map(result=>result.value);
  if(!loaded.length){setDetailError(results[0].reason.message);return;}
  setDetail(records.length===1 ? loaded[0] : {...combineRelationDetails(loaded),missingSources:records.length-loaded.length});
 }
 function closeEvidence(){
  detailAbort.current?.abort();setSelected(null);setDetail(null);setDetailError('');
 }
 const networkNodes=useMemo(()=>projection.nodes.filter(node=>node.type!=='Branch'),[projection]);
 const networkEdges=useMemo(()=>bundles.drawn.filter(edge=>!edge.ui),[bundles]);
 const nodeImages=useMemo(()=>graphImages(networkNodes,networkEdges),[networkNodes,networkEdges]);
 const focusedImage=focusedNode ? nodeImages.get(focusedNode.id) : null;
 useEffect(()=>{if(pendingBranch.current){network.current?.frame();pendingBranch.current=null;}},[projection]);
 const visibleEntities=projection.nodes.filter(node=>node.type!=='Branch');
 const shownEntities=visibleEntities.filter(node=>focus.visibleNodeIds.has(node.id)).length;
 const displayedFacts=projection.edges.filter(edge=>!edge.ui && (!edge.personnelClaim || bundles.byId.get(edge.id)[0].id===edge.id));
 const shownFacts=displayedFacts.filter(edge=>focus.visibleEdgeIds.has(edge.id)).length;
 const selectedFacts=displayedFacts.filter(edge=>edge.source===selectedNode||edge.target===selectedNode);
 const selectedType=focusedNode && graphNodeType(focusedNode.type);
 return <div className="gg-branch-explorer">
 <div className="gg-branch-tools" role="group" aria-label="Nhóm quan hệ">
   {BRANCHES.map(b=>{
    const Icon={people:Users,companies:Building2,owners:Landmark,events:CalendarDays}[b.id];
    const count=projection.groups.find(group=>group.id===b.id)?.total || 0;
    return <Button variant="secondary" key={b.id} aria-pressed={opened.includes(b.id)} onClick={()=>toggle(b.id)}><Icon size={16} aria-hidden="true"/>{b.label}<span className="gg-count" title="Số đối tượng trong các nguồn đã tải">{loading && !count ? '…' : count}</span></Button>;
   })}
  <Button variant="secondary" onClick={toggleAll}>{opened.length?'Thu tất cả nhánh':'Mở tất cả nhánh'}</Button>
 </div>
 {loading && <p role="status" className="gg-scope-note">Đang tải thêm dữ liệu cho nhánh… Sơ đồ hiện tại vẫn được giữ lại.</p>}
 {errors.length>0 && <div role="alert" className="gg-warning">Có nguồn chưa tải được: {errors.join('; ')} <button onClick={()=>void ensureSources()}>Thử lại nguồn lỗi</button></div>}
 {!loading && opened.some(id=>!projection.edges.some(e=>!e.ui && BRANCHES.find(b=>b.id===id).types.includes(e.type))) && <p className="gg-scope-note">Một số nhánh chưa có quan hệ phù hợp trong các nguồn đã tải. Không suy ra doanh nghiệp không có quan hệ đó.</p>}
  <div className="gg-cluster-pages">{projection.groups.filter(g=>g.open && (g.shown<g.total || g.shown>10)).map(g=><div key={g.id}><span>{g.label}: <strong>{g.shown}/{g.total}</strong> đối tượng trong nguồn đã tải</span>{g.shown<g.total && <button type="button" onClick={()=>{pendingBranch.current=g.id;setLimits(old=>({...old,[g.id]:(old[g.id]||10)+10}));}}>Xem thêm 10</button>}{g.shown>10 && <button type="button" onClick={()=>{pendingBranch.current=g.id;setLimits(old=>({...old,[g.id]:10}));}}>Thu về 10</button>}</div>)}</div>
  <div className="gg-map-layout" data-inspector={Boolean(focusedNode)}>
  <div className="gg-map">
   <GraphViewport focusLabel={focusedNode && `${focus.group?.label || 'Liên hệ trực tiếp'} · ${focusedNode.label}`}
     overview={`Đang hiển thị ${shownEntities} đối tượng · ${shownFacts} quan hệ`}
    frameLabel="Căn toàn bộ" onFrame={()=>frameGraph()} onZoom={zoom} onRestore={clearFocus}
     restoreLabel="Bỏ chọn">
    <GraphNetwork ref={network} nodes={networkNodes} edges={networkEdges} rootId="ui:company"
     visibleNodeIds={focus.visibleNodeIds} visibleEdgeIds={focus.visibleEdgeIds}
     selectedNodeId={focusedNode?.id} viewKey={company.ticker || company.label}
     onNodeSelect={id=>setSelectedNode(old=>old===id?null:id)} onEdgeSelect={evidence} onClearSelection={clearFocus}/>
   </GraphViewport>
   <div className="gg-map-footer">
    <GraphLegend />
    <p className="gg-map-instruction">{focusedNode ? 'Bấm lại đối tượng hoặc vùng trống để bỏ chọn.' : 'Chọn đối tượng để đọc liên hệ · Bấm đường nối để mở bằng chứng · Kéo nền để di chuyển hoặc xoay ở chế độ 3D'}</p>
   </div>
  </div>
   <aside className={`gg-selected${focusedNode?'':' gg-selection-picker'}`}>
    <div className="gg-inspector-heading"><h3>{focusedNode?'Chi tiết đối tượng':'Khám phá đối tượng'}</h3>{focusedNode && <button type="button" onClick={clearFocus} aria-label="Đóng chi tiết"><X size={18}/></button>}</div>
    <Select label="Chọn đối tượng trong sơ đồ" value={focusedNode?.id || ''} onChange={event=>event.target.value?setSelectedNode(event.target.value):clearFocus()}
     options={[{value:'',label:'Chọn một đối tượng'},...visibleEntities.map(node=>({value:node.id,label:`${node.label} · ${graphNodeType(node.type).label}`}))]}/>
   {focusedNode ? <>
    <div className="gg-inspector-entity" key={focusedNode.id}>
     <span className="gg-inspector-kind"><GraphMarker type={selectedType}/>{selectedType.label}</span>
     {focusedImage && <img className="gg-inspector-thumb" data-kind={focusedNode.type} src={focusedImage} alt="" loading="lazy"/>}
     <strong>{focusedNode.label}</strong>
    </div>
    {selectedFacts.length ? selectedFacts.map(({id,personnelClaim})=>{
     const fact=projection.facts.get(id);
     const date=fact.edge.temporal?.as_of || fact.edge.temporal?.valid_from || fact.edge.temporal?.valid_to;
     return <button className="gg-fact-row" type="button" key={id} onClick={()=>evidence(id)}>
      <span>{relationSentence(fact.edge,fact.graph.nodes)}</span>
       <small><ArrowUpRight size={14} aria-hidden="true"/>{personnelClaim?'Xem bằng chứng':`Xem ${fact.edge.evidence_count} bằng chứng`}{date && ` · ${displayDate(date)}`}</small>
     </button>;
    }) : <p>Mở nhánh để xem các liên hệ đã ghi nhận.</p>}
    </> : <p>Có thể chọn từ danh sách hoặc bấm trực tiếp trên sơ đồ.</p>}
  </aside>
 </div>
 <EvidenceDrawer selected={selected} detail={detail} error={detailError} onClose={closeEvidence} Evidence={Evidence}/>
 </div>;
}
