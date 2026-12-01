import {useEffect,useMemo,useRef,useState} from 'react';
import {Network} from 'vis-network';
import {DataSet} from 'vis-data';
import EvidenceDrawer from './EvidenceDrawer.jsx';
import {BRANCHES,projectBranches,focusContext,paddedCamera} from './branchModel.js';
import {relationLabel,entityNames} from './graphPresentation.js';
import {relationSentence} from './graphDiscovery.js';
export default function BranchExplorer({api,company,initialGraph,initialQuery,Evidence}){
 const host=useRef(null),network=useRef(null),data=useRef(null),callbacks=useRef({});
 const cache=useRef(new Map()),running=useRef(null),abort=useRef(null),detailAbort=useRef(null);
 const evidenceView=useRef(null);
 const [entries,setEntries]=useState([{graph:initialGraph,query:initialQuery}]);
 const [opened,setOpened]=useState([]),[loading,setLoading]=useState(false),[errors,setErrors]=useState([]),[selected,setSelected]=useState(null),[detail,setDetail]=useState(null),[detailError,setDetailError]=useState('');
 const [selectedNode,setSelectedNode]=useState(null);
 const [limits,setLimits]=useState({});
 const pendingBranch=useRef(null);
 const projection=useMemo(()=>projectBranches(company.ticker || company.label,entries,opened,limits),[company.ticker,company.label,entries,opened,limits]);
 const projectionRef=useRef(projection);projectionRef.current=projection;
 useEffect(()=>{cache.current.set(initialQuery.graph_version_id+':'+initialQuery.entity_id,{graph:initialGraph,query:initialQuery});},[]);
 useEffect(()=>()=>{abort.current?.abort();detailAbort.current?.abort();},[]);
 async function ensureSources(){
  if(running.current)return running.current;
  abort.current=new AbortController();const signal=abort.current.signal;
  setLoading(true);setErrors([]);
  running.current=(async()=>{
   const failed=[];
   for(const c of company.candidates){
    const key=c.version.graph_version_id+':'+c.node.id;if(cache.current.has(key))continue;
    const query={...initialQuery,graph_version_id:c.version.graph_version_id,entity_id:c.node.id};
    try{const graph=await api.graph(query,{signal});if(signal.aborted)return;cache.current.set(key,{graph,query});setEntries([...cache.current.values()]);}
    catch(e){if(signal.aborted)return;failed.push(e.message);}
   }
   if(!signal.aborted){setErrors(failed);setLoading(false);}running.current=null;
  })();return running.current;
 }
 function frameGraph(branch=null,animate=true){
  if(!network.current||!host.current)return;
  const graph=projectionRef.current;
  const groups=graph.groups.filter(g=>g.open && (!branch||g.id===branch));
  const bounds=[{x:-80,y:-80,width:160,height:160},...groups];
  if(!groups.length)bounds.push(...graph.nodes.map(n=>({x:n.x-120,y:n.y-60,width:240,height:120})));
  const camera=paddedCamera(bounds,host.current.clientWidth,host.current.clientHeight,96,.8);
  if(camera)network.current.moveTo({...camera,animation:animate&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches?{duration:320,easingFunction:'easeInOutQuad'}:false});
 }
 function toggle(id){pendingBranch.current=id;setSelectedNode(null);setOpened(old=>old.includes(id)?old.filter(x=>x!==id):[...old,id]);void ensureSources();}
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
 callbacks.current={clear:()=>setSelectedNode(null),node:id=>{if(id.startsWith('ui:more:')){const branch=id.slice(8);pendingBranch.current=branch;setSelectedNode(null);setLimits(old=>({...old,[branch]:(old[branch]||10)+10}));return;}setSelectedNode(old=>old===id?null:id);if(id.startsWith('ui:branch:'))toggle(id.slice(10));else if(id==='ui:company')setOpened(old=>old.length?[]:BRANCHES.map(b=>b.id));if(id==='ui:company')void ensureSources();},edge:evidence};
 useEffect(()=>{
  const nodes=new DataSet(),edges=new DataSet();data.current={nodes,edges};
  const n=new Network(host.current,{nodes,edges},{physics:false,layout:{improvedLayout:false},nodes:{shape:'dot',size:30,font:{size:15,face:'Arial',color:'#23364b',strokeWidth:4,strokeColor:'#ffffff',multi:false},borderWidth:2},edges:{font:{size:11,strokeWidth:4,strokeColor:'#f7f9fc'},smooth:{type:'dynamic'},arrows:{to:{enabled:true,scaleFactor:.5}}},interaction:{hover:true}});
  n.on('beforeDrawing',ctx=>{
   for(const g of projectionRef.current.groups.filter(g=>g.open)){
    ctx.save();ctx.fillStyle='#f7faff';ctx.strokeStyle='#dbe4ef';ctx.lineWidth=1.5;
    ctx.beginPath();ctx.roundRect(g.x,g.y,g.width,g.height,20);ctx.fill();ctx.stroke();ctx.restore();
   }
  });
  network.current=n;n.on('click',p=>{if(p.nodes.length)callbacks.current.node(p.nodes[0]);else if(p.edges.length)callbacks.current.edge(p.edges[0]);else callbacks.current.clear();});
  return()=>{n.destroy();network.current=null;};
 },[]);
 useEffect(()=>{
  if(!data.current)return;
  const {nodes,edges}=data.current,ns=new Set(projection.nodes.map(n=>n.id)),es=new Set(projection.edges.map(e=>e.id));
  edges.remove(edges.getIds().filter(id=>!es.has(id)));nodes.remove(nodes.getIds().filter(id=>!ns.has(id)));
  const old=network.current.getPositions();
  const fresh=projection.nodes.filter(n=>!nodes.get(n.id) && !n.id.startsWith('ui:'));
  nodes.update(projection.nodes.map(n=>({...n,...(old[n.id]||{}),shape:n.id==='ui:company'?'dot':'box',margin:12,widthConstraint:n.id==='ui:company'?undefined:{minimum:150,maximum:175},heightConstraint:n.id==='ui:company'?undefined:{minimum:48},size:n.id==='ui:company'?38:28,color:n.type==='Branch'?'#e8effb':n.type==='Person'?'#bfdbfe':n.type==='Event'?'#fed7aa':'#b7f0be',label:n.type==='Branch'?n.label:n.label+(n.caption?'\n'+(n.caption.length>36?n.caption.slice(0,36)+'…':n.caption):'')})));
  edges.update(projection.edges.map(e=>({id:e.id,from:e.source,to:e.target,label:'',hidden:!!e.membership,dashes:false,color:e.ui?'#b8c7d9':'#7b8da2',arrows:{to:{enabled:!e.ui}}})));
  if(nodes.length<=5)frameGraph(null,false);
  if(pendingBranch.current){
   const branch=pendingBranch.current,g=projection.groups.find(g=>g.id===branch);
   if(g?.open && g.shown>0){frameGraph(branch);pendingBranch.current=null;}
   else if(!g?.open)pendingBranch.current=null;
  }
  let frame;
  if(fresh.length && !window.matchMedia('(prefers-reduced-motion: reduce)').matches){
   const start=performance.now();
   const tick=now=>{
    const t=Math.min(1,(now-start)/300),ease=1-Math.pow(1-t,3);
    nodes.update(fresh.map(n=>{const parent=projection.nodes.find(p=>p.id==='ui:branch:'+JSON.parse(n.id)[0]);return {id:n.id,x:(parent?.x||0)+(n.x-(parent?.x||0))*ease,y:(parent?.y||0)+(n.y-(parent?.y||0))*ease};}));
    if(t<1)frame=requestAnimationFrame(tick);
   };frame=requestAnimationFrame(tick);
  }
  return()=>cancelAnimationFrame(frame);
 },[projection]);
 useEffect(()=>{
  if(!data.current)return;
  const {active,neighbors,edgeIds}=focusContext(projection,selectedNode);
  const palette={Company:{background:'#bce5d0',border:'#347d5b'},Person:{background:'#c2dcfa',border:'#3c79b9'},Event:{background:'#fbd9ac',border:'#af752d'},Branch:{background:'#edf3fb',border:'#849cbb'}};
  data.current.nodes.update(projection.nodes.map(node=>{
   const chosen=node.id===active,dim=!!active&&!neighbors.has(node.id),base=palette[node.type]||palette.Company;
   return {id:node.id,opacity:chosen?1:active?(dim?.18:.72):1,borderWidth:chosen?5:2,size:node.id==='ui:company'?(chosen?60:48):(chosen?50:36),
    color:{...base,border:chosen?'#2456a2':base.border,highlight:{...base,border:'#2456a2'},hover:{...base,border:'#2456a2'}},
    font:{face:chosen?'Arial Black':'Arial',size:chosen?19:node.type==='Branch'?17:16,color:dim?'#aeb8c3':'#20364e',strokeWidth:chosen?5:3,strokeColor:'#ffffff'},
    shadow:chosen?{enabled:true,color:'rgba(36,86,162,.28)',size:16,x:0,y:4}:{enabled:false}};
  }));
  data.current.edges.update(projection.edges.map(edge=>{
   const emphasis=!!active&&edgeIds.has(edge.id),dim=!!active&&!emphasis;
   return {id:edge.id,width:emphasis?2.5:edge.ui?1:1.4,color:{color:dim?'rgba(148,163,184,.13)':emphasis?'#2456a2':edge.ui?'#9aaec8':'rgba(128,146,166,.2)',highlight:'#2456a2',inherit:false},
    hidden:!!edge.membership&&!emphasis,label:emphasis&&!edge.ui?relationLabel(edge):'',font:{size:emphasis?12:0,color:emphasis?'#244c7a':'#6b7e92',strokeWidth:4,strokeColor:'#ffffff'}};
  }));
 },[projection,selectedNode]);
 const selectedFacts=[...projection.facts.entries()].filter(([id])=>{const e=projection.edges.find(e=>e.id===id);return e.source===selectedNode||e.target===selectedNode;});
 return <div className="gg-branch-explorer"><header className="gg-explorer-heading"><div><span>Biểu đồ tri thức</span><h3>{company.ticker} · Mối liên hệ có nguồn</h3></div><div className="gg-graph-counts"><strong>{projection.nodes.filter(n=>n.type!=='Branch').length}</strong> đối tượng <span>·</span> <strong>{projection.facts.size}</strong> quan hệ đang hiện</div></header><p className="gg-scope-note">Bấm Nhân sự, Công ty liên quan, Cổ đông hoặc Sự kiện để bung nhánh; bấm lại để thu. Các nhánh khác giữ nguyên. Bấm đường quan hệ để xem bằng chứng.</p>
 <div className="gg-branch-tools">{BRANCHES.map(b=><button type="button" key={b.id} aria-pressed={opened.includes(b.id)} onClick={()=>toggle(b.id)}>{b.label} {opened.includes(b.id)?'−':'+'}</button>)}<button type="button" onClick={()=>frameGraph()}>Căn toàn bộ sơ đồ</button></div>
 {loading && <p role="status" className="gg-scope-note">Đang tải thêm dữ liệu cho nhánh… Sơ đồ hiện tại vẫn được giữ lại.</p>}
 {errors.length>0 && <div role="alert" className="gg-warning">Có nguồn chưa tải được: {errors.join('; ')} <button onClick={()=>void ensureSources()}>Thử lại nguồn lỗi</button></div>}
 {!loading && opened.some(id=>!projection.edges.some(e=>!e.ui && BRANCHES.find(b=>b.id===id).types.includes(e.type))) && <p className="gg-scope-note">Một số nhánh chưa có quan hệ phù hợp trong các nguồn đã tải. Không suy ra doanh nghiệp không có quan hệ đó.</p>}
 <div className="gg-cluster-pages">{projection.groups.filter(g=>g.open).map(g=><div key={g.id}><span>{g.label}: <strong>{g.shown}/{g.total}</strong> bản ghi đã tải</span>{g.shown<g.total && <button type="button" onClick={()=>{pendingBranch.current=g.id;setLimits(old=>({...old,[g.id]:(old[g.id]||10)+10}));}}>Xem thêm 10</button>}{g.shown>10 && <button type="button" onClick={()=>{pendingBranch.current=g.id;setLimits(old=>({...old,[g.id]:10}));}}>Thu về 10</button>}</div>)}</div>
 <div className="gg-focus-toolbar"><div className="gg-graph-legend"><span><i className="company"/>Doanh nghiệp</span><span><i className="person"/>Nhân sự</span><span><i className="event"/>Sự kiện</span></div><button type="button" disabled={!selectedNode} onClick={()=>setSelectedNode(null)}>Bỏ tập trung</button></div>
 <div ref={host} aria-label="Biểu đồ tri thức mở thu theo nhánh" style={{height:'clamp(420px, 76dvh, 900px)',minHeight:420,background:'#ffffff',border:'1px solid #dce4ee',borderRadius:8}}/>
 <p className="gg-scope-note">Các node nhóm và đường nét đứt là điều khiển giao diện. Mỗi quan hệ giữ nguyên phiên nguồn, thời gian và bằng chứng; không gộp danh tính người cùng tên hoặc xác nhận chức vụ hiện tại.</p>
 <aside className="gg-node-info" aria-live="polite">{selectedNode && projection.nodes.some(n=>n.id===selectedNode)?<><div className="gg-node-title"><div><span>{entityNames[projection.nodes.find(n=>n.id===selectedNode)?.type] || 'Nhóm nội dung'}</span><h3>{projection.nodes.find(n=>n.id===selectedNode)?.label}</h3></div><button type="button" onClick={()=>setSelectedNode(null)}>Bỏ chọn</button></div>{selectedFacts.length?selectedFacts.map(([id,fact])=><button className="gg-fact-row" type="button" key={id} onClick={()=>evidence(id)}><span>{relationSentence(fact.edge,fact.graph.nodes)}</span><small>Xem {fact.edge.evidence_count} bằng chứng →</small></button>):<p>Bấm dấu + trên nhóm để mở liên hệ; bấm đường quan hệ để xem bằng chứng.</p>}</>:<p>Chọn một người hoặc doanh nghiệp để làm nổi bật các liên hệ trực tiếp. Bấm nền trắng để xem lại toàn bộ.</p>}</aside>
 <EvidenceDrawer selected={selected} detail={detail} error={detailError} onClose={closeEvidence} Evidence={Evidence}/>
 </div>;
}
