import {connectedNodeIds} from './graphPresentation.js';

export const BRANCHES=[
 {id:'people',label:'Nhân sự',types:['HOLDS_ROLE','FORMER_ROLE']},
 {id:'companies',label:'Công ty liên quan',types:['HAS_SUBSIDIARY','HAS_ASSOCIATE','COOPERATES_WITH']},
 {id:'owners',label:'Cổ đông',types:['OWNS_SHARES']},
 {id:'events',label:'Sự kiện',types:['INVOLVES','APPOINTS','DISMISSES','RESIGNS','REQUESTS_RESIGNATION']},
];
export const BRANCH_FRAME_WIDTH = 620;

const nodeKey = (branch, version, id) => JSON.stringify([branch, version, id]);
const normalize = value => typeof value === 'string' ? value.normalize('NFC').trim().replace(/\s+/g,' ').toLowerCase() : '';

function matchingPersonnel(entries) {
 const claims = new Map(), memberships = new Map();
 for (const {graph,query} of entries) {
  if (graph.meta?.serving_scope !== 'SOURCE_DOCUMENT_ASSERTIONS') continue;
  const version = query.graph_version_id;
  const people = new Map(graph.nodes.filter(node=>node.type==='Person').map(node=>[node.id,node.label]));
  for (const edge of graph.edges) {
   if (edge.target !== query.entity_id || !BRANCHES[0].types.includes(edge.type)) continue;
   const name = normalize(people.get(edge.source)), position = normalize(edge.attributes?.position);
   const document = edge.evidence_preview?.document_id;
   if (!name || !position || typeof document !== 'string' || !document.trim()) continue;
   const {as_of,valid_from,valid_to} = edge.temporal || {};
   const claim = JSON.stringify([name,position,edge.type,document,as_of,valid_from,valid_to]);
   const node = nodeKey('people',version,edge.source);
   const records = claims.get(claim) || [];
   records.push({version,node,edge:nodeKey('people',version,edge.id)});
   claims.set(claim,records);
   const keys = memberships.get(node) || new Set();
   keys.add(claim);
   memberships.set(node,keys);
  }
 }
 const aliases = new Map(), groupedEdges = new Map();
 for (const [claim,records] of claims) {
  const versions = new Set(records.map(record=>record.version));
  const members = new Set(records.map(record=>record.node));
  // Leave an ambiguous match alone when one version already has distinct people for the claim.
  if (versions.size < 2 || members.size !== versions.size || records.some(record=>memberships.get(record.node).size !== 1)) continue;
  for (const record of records) {
   aliases.set(record.node,records[0].node);
   groupedEdges.set(record.edge,claim);
  }
 }
 return {aliases,groupedEdges};
}

export function projectBranches(ticker,entries,opened,limits={}){
 const center='ui:company',nodes=[{id:center,label:ticker,type:'Company',x:0,y:0}],edges=[],facts=new Map(),groups=[];
 const {aliases,groupedEdges} = matchingPersonnel(entries);
 for(const [index,b] of BRANCHES.entries()){
  const upper = groups[index - 2];
   const bx = index % 2 ? 390 : -390;
  const top = upper ? Math.max(85, upper.open ? upper.y + upper.height + 44 : 85) : -322;
  const bid='ui:branch:'+b.id,members=[],allFacts=[];
  for(const {graph,query} of entries){
   const gid=query.graph_version_id;
   for(const e of graph.edges.filter(e=>b.types.includes(e.type))){
     const nodeId=id=>{
      if(id===query.entity_id)return center;
      const key=nodeKey(b.id,gid,id);
      return aliases.get(key) || key;
     };
     const id=nodeKey(b.id,gid,e.id), personnelClaim=groupedEdges.get(id);
     const mapped={...e,id,source:nodeId(e.source),target:nodeId(e.target)};
     if(personnelClaim)mapped.personnelClaim=personnelClaim;
     allFacts.push({mapped,original:{edge:e,version:gid,graph}});
    for(const endpoint of [e.source,e.target])if(endpoint!==query.entity_id){
     const n=graph.nodes.find(n=>n.id===endpoint),key=nodeId(endpoint);
     if(n && !members.some(n=>n.id===key)){
      const role=e.attributes?.position;
      members.push({...n,id:key,caption:role?String(role):''});
     }
    }
   }
  }
  const limit=Math.max(1,Number(limits[b.id])||10),shown=opened.includes(b.id)?members.slice(0,limit):[];
  const open = opened.includes(b.id);
  const hasMore = shown.length < members.length;
   const lastRow = top + 120 + Math.max(0, Math.ceil(shown.length / 2) - 1) * 116;
   nodes.push({id:bid,type:'Branch',branchId:b.id,label:b.label+'\n'+(open?`${shown.length} / ${members.length} đối tượng`:`${members.length} đối tượng`),x:bx,y:top+40});
  edges.push({id:bid,source:center,target:bid,ui:true});
  groups.push({id:b.id,label:b.label,total:members.length,shown:shown.length,open,x:bx-BRANCH_FRAME_WIDTH/2,y:top,
   width:BRANCH_FRAME_WIDTH,height:lastRow-top+(hasMore ? 122 : 55)});
  if(!open)continue;
  const ids=new Set([center,...shown.map(n=>n.id)]);
  for(const {mapped,original} of allFacts)if(ids.has(mapped.source)&&ids.has(mapped.target)){edges.push(mapped);facts.set(mapped.id,original);}
  if(hasMore){
   nodes.push({id:'ui:more:'+b.id,type:'Branch',branchId:b.id,label:`Xem thêm ${Math.min(10,members.length-shown.length)} bản ghi +`,x:bx,y:lastRow+80});
  }
  shown.forEach((n,i)=>{
    nodes.push({...n,branchId:b.id,x:bx-150+(i%2)*300,y:top+120+Math.floor(i/2)*116});
   edges.push({id:bid+':'+n.id,source:bid,target:n.id,ui:true,membership:true});
  });
 }
 return {nodes,edges,facts,groups};
}

export function focusContext(projection,selectedId){
 const selected=projection.nodes.find(node=>node.id===selectedId && node.type!=='Branch') || null;
 const group=projection.groups.find(group=>group.open && group.id===selected?.branchId);
 const scopedIds=new Set(group?projection.nodes.filter(node=>node.type!=='Branch'&&node.branchId===group.id).map(node=>node.id):[]);
 const factualEdges=projection.edges.filter(edge=>!edge.ui);
 const related=group?connectedNodeIds(selected.id,factualEdges):null;
 return {
  selected,
  group,
  visibleNodeIds:new Set(projection.nodes.filter(node=>!scopedIds.has(node.id)||related.has(node.id)).map(node=>node.id)),
  visibleEdgeIds:new Set(projection.edges.filter(edge=>!edge.membership && (
   edge.ui || (!scopedIds.has(edge.source) && !scopedIds.has(edge.target)) || edge.source===selectedId || edge.target===selectedId
  )).map(edge=>edge.id)),
 };
}

export function pointInBranch(group,point){
 return Boolean(group && point && point.x>=group.x && point.x<=group.x+group.width &&
  point.y>=group.y && point.y<=group.y+group.height);
}

export function paddedCamera(bounds,width,height,padding=80,maxScale=.8){
 const valid=bounds.filter(b=>[b.x,b.y,b.width,b.height].every(Number.isFinite));
 if(!valid.length||width<=0||height<=0)return null;
 const left=Math.min(...valid.map(b=>b.x)),top=Math.min(...valid.map(b=>b.y));
 const right=Math.max(...valid.map(b=>b.x+b.width)),bottom=Math.max(...valid.map(b=>b.y+b.height));
 return {position:{x:(left+right)/2,y:(top+bottom)/2},scale:Math.min(maxScale,width/(right-left+padding*2),height/(bottom-top+padding*2))};
}
