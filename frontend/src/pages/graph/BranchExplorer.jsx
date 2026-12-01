import {useEffect,useMemo,useRef,useState} from 'react';
import {Network} from 'vis-network';
import {DataSet} from 'vis-data';
import {Button,Select} from '../../shared/ui/index.js';
import EvidenceDrawer from './EvidenceDrawer.jsx';
import GraphLegend, {GraphMarker} from './GraphLegend.jsx';
import GraphViewport from './GraphViewport.jsx';
import {playGraphFlow} from './graphFlow.js';
import {BRANCHES,projectBranches,focusContext,paddedCamera,pointInBranch} from './branchModel.js';
import {bundleGraphEdges,compactLabel,displayDate,graphEdgeCurve,graphTooltip,groupGraphEdges,relationLabel,relationNames,settleGraphNodes} from './graphPresentation.js';
import {graphEdgeAppearance,graphNodeAppearance,graphNodeType,graphStyle} from './graphTypes.js';
import {relationSentence} from './graphDiscovery.js';
export default function BranchExplorer({api,company,initialGraph,initialQuery,Evidence}){
 const host=useRef(null),network=useRef(null),data=useRef(null),callbacks=useRef({});
 const cache=useRef(new Map()),running=useRef(null),abort=useRef(null),detailAbort=useRef(null);
 const evidenceView=useRef(null);
 const stopFlow=useRef(null);
 const stopEntrance=useRef(null);
 const branchOffsets=useRef(new Map());
 const branchDrag=useRef(null);
 const [entries,setEntries]=useState([{graph:initialGraph,query:initialQuery}]);
 const [opened,setOpened]=useState([]),[loading,setLoading]=useState(false),[errors,setErrors]=useState([]),[selected,setSelected]=useState(null),[detail,setDetail]=useState(null),[detailError,setDetailError]=useState('');
 const [selectedNode,setSelectedNode]=useState(null);
 const [limits,setLimits]=useState({});
 const pendingBranch=useRef(null);
 const projection=useMemo(()=>projectBranches(company.ticker || company.label,entries,opened,limits),[company.ticker,company.label,entries,opened,limits]);
 const projectionRef=useRef(projection);projectionRef.current=projection;
 const focus=useMemo(()=>focusContext(projection,selectedNode),[projection,selectedNode]);
 const bundles=useMemo(()=>bundleGraphEdges(projection.edges),[projection]);
 const edgeGroups=useMemo(()=>groupGraphEdges(bundles.drawn),[bundles]);
 const layout=useRef(new Map()),activeGroup=useRef(null);
 activeGroup.current=focus.group?.id;
 const focusedNode=focus.selected;
 const flowId=focusedNode?.id;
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
     if(branchDrag.current)branchDrag.current.sourcesChanged=true;
     else setEntries([...cache.current.values()]);
    }
    catch(e){if(signal.aborted)return;failed.push(e.message);}
   }
   if(!signal.aborted){setErrors(failed);setLoading(false);}running.current=null;
  })();return running.current;
 }
 function branchPosition(item,branchId=item?.branchId){
  const offset=branchOffsets.current.get(branchId);
  return item && offset ? {...item,x:item.x+offset.x,y:item.y+offset.y} : item;
 }
 function frameGraph(branch=null,animate=true){
  if(!network.current||!host.current)return;
  const graph=projectionRef.current;
  const groups=graph.groups.filter(g=>g.open && (!branch||g.id===branch)).map(g=>branchPosition(g,g.id));
  const width=host.current.clientWidth;
  const bounds=[...groups];
  if(!branch || width>=600)bounds.push({x:-40,y:-40,width:80,height:80});
  if(!branch)bounds.push(...graph.nodes.filter(n=>n.type==='Branch').map(n=>branchPosition(n))
   .map(n=>({x:n.x-86,y:n.y-30,width:172,height:60})));
  const camera=paddedCamera(bounds,width,host.current.clientHeight,24,1.1);
  if(camera)network.current.moveTo({...camera,animation:animate&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches?{duration:240,easingFunction:'easeInOutQuad'}:false});
 }
 function zoom(factor) {
  const view = network.current;
  if (view) view.moveTo({ scale: Math.max(.15, Math.min(3, view.getScale() * factor)), animation: false });
 }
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
  const fact=projectionRef.current.facts.get(id);if(!fact)return;
  detailAbort.current?.abort();const controller=new AbortController();detailAbort.current=controller;
  if(network.current)evidenceView.current={position:network.current.getViewPosition(),scale:network.current.getScale()};
  setSelected(fact);setDetail(null);setDetailError('');
  try{const result=await api.relation(fact.edge.id,fact.version,fact.edge,{signal:controller.signal});if(!controller.signal.aborted)setDetail(result);}
  catch(e){if(!controller.signal.aborted)setDetailError(e.message);}
 }
 function closeEvidence(){
  detailAbort.current?.abort();setSelected(null);setDetail(null);setDetailError('');
  if(network.current && evidenceView.current)network.current.moveTo({...evidenceView.current,animation:false});
 }
 callbacks.current={click:p=>{
  const id=p.nodes[0];
  if(id && id===selectedNode){clearFocus();return;}
  const clickedBranch=projectionRef.current.nodes.find(node=>node.id===id)?.branchId;
  if(focus.group && (clickedBranch ? clickedBranch===focus.group.id : pointInBranch(branchPosition(focus.group,focus.group.id),p.pointer?.canvas))){
   clearFocus();return;
  }
  if(!id){
   if(p.edges.length)void evidence(p.edges[0]);
   else if(!focus.group)clearFocus();
   return;
  }
  if(id.startsWith('ui:more:')){
   const branch=id.slice(8);
   pendingBranch.current=branch;
   if(!focus.group || focus.group.id===branch)clearFocus();
   setLimits(old=>({...old,[branch]:(old[branch]||10)+10}));
  }else if(id.startsWith('ui:branch:'))toggle(id.slice(10));
  else setSelectedNode(id);
 }};
 useEffect(()=>{
  const nodes=new DataSet(),edges=new DataSet();data.current={nodes,edges};
  const n=new Network(host.current,{nodes,edges},{
   physics:false, layout:{improvedLayout:false},
   nodes:{size:22,chosen:false,font:{size:graphStyle.nodeFontSize,face:graphStyle.font,color:graphStyle.text,multi:false,strokeWidth:0}},
   edges:{chosen:false,font:{size:graphStyle.edgeFontSize+1,face:graphStyle.font,color:graphStyle.edgeText,strokeWidth:5,strokeColor:graphStyle.background},arrows:{to:{enabled:true,scaleFactor:.72}}},
   interaction:{hover:true,tooltipDelay:180,selectConnectedEdges:false},
  });
  n.on('dragStart',({nodes:dragged,pointer})=>{
   const id=n.getNodeAt(pointer.DOM);
   if(!dragged.includes(id) || !id?.startsWith('ui:branch:'))return;
   stopEntrance.current?.();
   const branch=id.slice(10);
   // vis-network snapshots the selection after dragStart and moves it as one unit.
   n.selectNodes(projectionRef.current.nodes.filter(node=>node.branchId===branch).map(node=>node.id),false);
   branchDrag.current={branch,origin:pointer.DOM,offset:branchOffsets.current.get(branch)||{x:0,y:0}};
  });
  n.on('dragging',({pointer})=>{
   const drag=branchDrag.current;
   if(!drag)return;
   const scale=n.getScale();
   branchOffsets.current.set(drag.branch,{x:drag.offset.x+(pointer.DOM.x-drag.origin.x)/scale,
    y:drag.offset.y+(pointer.DOM.y-drag.origin.y)/scale});
  });
  n.on('dragEnd',()=>{
   const drag=branchDrag.current;
   if(!drag)return;
   branchDrag.current=null;
   n.unselectAll();
   if(drag.sourcesChanged)setEntries([...cache.current.values()]);
  });
  n.on('beforeDrawing',ctx=>{
   for(const base of projectionRef.current.groups.filter(g=>g.open)){
    const g=branchPosition(base,base.id);
    const active=g.id===activeGroup.current;
    ctx.save();
    const wash=ctx.createLinearGradient(g.x,g.y,g.x+g.width,g.y+g.height);
    wash.addColorStop(0,active?'#123c5899':'#142c4866');
    wash.addColorStop(1,active?'#0c334c55':'#0b213355');
    ctx.fillStyle=wash;ctx.strokeStyle=active?'#54b8e4':'#386080';ctx.lineWidth=active?2.4:1.5;
    ctx.beginPath();
    ctx.roundRect(g.x,g.y,g.width,g.height,14);
    ctx.fill();
    if(active){ctx.shadowColor='#52cfff66';ctx.shadowBlur=11;}
    ctx.stroke();
    ctx.restore();
   }
  });
  network.current=n;n.on('click',p=>callbacks.current.click(p));
  return()=>{stopFlow.current?.();n.destroy();network.current=null;};
 },[]);
 useEffect(()=>{
  if(!data.current)return;
  const {nodes,edges}=data.current,ns=new Set(projection.nodes.map(n=>n.id)),es=new Set(bundles.drawn.map(e=>e.id));
  edges.remove(edges.getIds().filter(id=>!es.has(id)));nodes.remove(nodes.getIds().filter(id=>!ns.has(id)));
  const old=network.current.getPositions(),previous=layout.current;
  const positioned=projection.nodes.map(n=>{
   const position=old[n.id],last=previous.get(n.id);
   const target=branchPosition(n);
   const label=n.type==='Branch' ? n.label : compactLabel(n.ticker || n.label,n.type==='Person'?14:17,2);
   return {...n,x:position&&last?n.x+position.x-last.x:target.x,
    y:position&&last?n.y+position.y-last.y:target.y,
    margin:n.id==='ui:company'?13:n.type==='Person'?4:8,widthConstraint:{maximum:n.type==='Branch'?198:128},
    label};
  });
  const fresh=positioned.filter(n=>!nodes.get(n.id) && !n.id.startsWith('ui:'));
  nodes.update(positioned);
  layout.current=new Map(projection.nodes.map(n=>[n.id,n]));
  edges.update(bundles.drawn.map(e=>{
   const count=bundles.byId.get(e.id).length;
   const title=relationLabel(e);
   return {id:e.id,from:e.source,to:e.target,label:'',hidden:!!e.membership,
    title:e.ui?undefined:graphTooltip(count>1?`${title} · ${count} bản ghi`:title),
    smooth:e.ui?false:graphEdgeCurve(e,edgeGroups.get(e.id)),
    dashes:!!e.ui,arrows:{to:{enabled:!e.ui&&e.type!=='COOPERATES_WITH'}}};
  }));
  if(nodes.length<=5)frameGraph(null,false);
  if(pendingBranch.current==='all'){
   frameGraph();
   pendingBranch.current=null;
  }else if(pendingBranch.current){
   const branch=pendingBranch.current,g=projection.groups.find(g=>g.id===branch);
   if(g?.open && g.shown>0){frameGraph(branch);pendingBranch.current=null;}
   else if(!g?.open)pendingBranch.current=null;
  }
  stopEntrance.current=settleGraphNodes(nodes,fresh);
  return stopEntrance.current;
 },[projection,bundles,edgeGroups]);
 useEffect(()=>{
  if(!data.current||!network.current)return;
  data.current.nodes.update(projection.nodes.map(node=>({
   id:node.id,...graphNodeAppearance(node.type,{root:node.id==='ui:company',selected:node.id===focusedNode?.id,
    related:Boolean(focus.group && node.branchId===focus.group.id && focus.visibleNodeIds.has(node.id))}),
   title:node.id===focusedNode?.id?'':graphTooltip(node.caption?`${node.label}\n${node.caption}`:node.label),
   hidden:!focus.visibleNodeIds.has(node.id),
  })));
  data.current.edges.update(bundles.drawn.map(edge=>{
   const incident=focus.group && !edge.ui && (edge.source===focusedNode.id || edge.target===focusedNode.id);
   const count=bundles.byId.get(edge.id).length;
   const caption=relationNames[edge.type] || edge.type;
   return {id:edge.id,hidden:!focus.visibleEdgeIds.has(edge.id),
    label:incident && edgeGroups.get(edge.id)[0]===edge.id ? (count>1?`${caption} · ${count} bản ghi`:caption) : '',
    ...graphEdgeAppearance({focused:incident,control:edge.ui,collaboration:edge.type==='COOPERATES_WITH'})};
  }));
 },[projection,bundles,edgeGroups,focus,focusedNode]);
 useEffect(()=>{
  stopFlow.current=flowId && data.current ? playGraphFlow(network.current,data.current.edges.get(),flowId) : null;
  return ()=>stopFlow.current?.();
 },[flowId,projection]);
 const visibleEntities=projection.nodes.filter(node=>node.type!=='Branch');
 const shownEntities=visibleEntities.filter(node=>focus.visibleNodeIds.has(node.id)).length;
 const shownFacts=[...projection.facts.keys()].filter(id=>focus.visibleEdgeIds.has(id)).length;
 const selectedFacts=[...projection.facts.entries()].filter(([id])=>{const e=projection.edges.find(e=>e.id===id);return e.source===selectedNode||e.target===selectedNode;});
 const selectedType=focusedNode && graphNodeType(focusedNode.type);
 return <div className="gg-branch-explorer">
 <div className="gg-branch-tools" role="group" aria-label="Nhóm quan hệ">
  {BRANCHES.map(b=><Button variant="secondary" key={b.id} aria-pressed={opened.includes(b.id)} onClick={()=>toggle(b.id)}>{b.label} {opened.includes(b.id)?'−':'+'}</Button>)}
  <Button variant="secondary" onClick={toggleAll}>{opened.length?'Thu tất cả nhánh':'Mở tất cả nhánh'}</Button>
 </div>
 {loading && <p role="status" className="gg-scope-note">Đang tải thêm dữ liệu cho nhánh… Sơ đồ hiện tại vẫn được giữ lại.</p>}
 {errors.length>0 && <div role="alert" className="gg-warning">Có nguồn chưa tải được: {errors.join('; ')} <button onClick={()=>void ensureSources()}>Thử lại nguồn lỗi</button></div>}
 {!loading && opened.some(id=>!projection.edges.some(e=>!e.ui && BRANCHES.find(b=>b.id===id).types.includes(e.type))) && <p className="gg-scope-note">Một số nhánh chưa có quan hệ phù hợp trong các nguồn đã tải. Không suy ra doanh nghiệp không có quan hệ đó.</p>}
 <div className="gg-cluster-pages">{projection.groups.filter(g=>g.open).map(g=><div key={g.id}><span>{g.label}: <strong>{g.shown}/{g.total}</strong> bản ghi đã tải</span>{g.shown<g.total && <button type="button" onClick={()=>{pendingBranch.current=g.id;setLimits(old=>({...old,[g.id]:(old[g.id]||10)+10}));}}>Xem thêm 10</button>}{g.shown>10 && <button type="button" onClick={()=>{pendingBranch.current=g.id;setLimits(old=>({...old,[g.id]:10}));}}>Thu về 10</button>}</div>)}</div>
 <div className="gg-map-layout">
  <div className="gg-map">
   <GraphViewport focusLabel={focusedNode && `${focus.group?.label || 'Liên hệ trực tiếp'} · ${focusedNode.label}`}
    overview={`${shownEntities} đối tượng · ${shownFacts} bản ghi quan hệ`}
    frameLabel="Căn toàn bộ" onFrame={()=>frameGraph()} onZoom={zoom} onRestore={clearFocus}
    restoreLabel={focus.group?'Hiện lại cả khung':'Bỏ chọn'}>
    <div ref={host} className="absolute inset-0 h-full w-full" role="img" aria-label={focus.group?`Liên hệ trực tiếp của ${focusedNode.label} trong khung ${focus.group.label}`:'Biểu đồ tri thức mở thu theo nhánh'}/>
   </GraphViewport>
   <div className="gg-map-footer">
    <GraphLegend branches />
    <p className="gg-map-instruction">{focus.group ? `Bấm lại trong khung ${focus.group.label} để hiện đủ.` :
     focusedNode ? 'Bấm lại thực thể hoặc vùng trống để bỏ chọn.' : 'Bấm tiêu đề để mở nhóm. Kéo tiêu đề để di chuyển cả khung.'}</p>
   </div>
  </div>
  <aside className="gg-selected">
   <h3>Đối tượng đang chọn</h3>
   <Select label="Thực thể trên sơ đồ" value={focusedNode?.id || ''} onChange={event=>event.target.value?setSelectedNode(event.target.value):clearFocus()}
    options={[{value:'',label:'Chọn một thực thể'},...visibleEntities.map(node=>({value:node.id,label:node.label}))]}/>
   {focusedNode ? <>
    <div className="gg-inspector-entity" key={focusedNode.id}>
     <span className="gg-inspector-kind"><GraphMarker type={selectedType}/>{selectedType.label}</span>
     <strong>{focusedNode.label}</strong>
    </div>
    {selectedFacts.length ? selectedFacts.map(([id,fact])=>{
     const date=fact.edge.temporal?.as_of || fact.edge.temporal?.valid_from || fact.edge.temporal?.valid_to;
     return <button className="gg-fact-row" type="button" key={id} onClick={()=>evidence(id)}>
      <span>{relationSentence(fact.edge,fact.graph.nodes)}</span>
      <small>Xem {fact.edge.evidence_count} bằng chứng{date && ` · ${displayDate(date)}`}</small>
     </button>;
    }) : <p>Mở nhánh để xem các liên hệ đã ghi nhận.</p>}
   </> : <p>Chọn một thực thể để xem các liên hệ trực tiếp và bằng chứng.</p>}
  </aside>
 </div>
 <EvidenceDrawer selected={selected} detail={detail} error={detailError} onClose={closeEvidence} Evidence={Evidence}/>
 </div>;
}
