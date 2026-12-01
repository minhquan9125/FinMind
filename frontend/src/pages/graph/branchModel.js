export const BRANCHES=[
 {id:'people',label:'Nhân sự',types:['HOLDS_ROLE','FORMER_ROLE','APPOINTS','DISMISSES','RESIGNS','REQUESTS_RESIGNATION']},
 {id:'companies',label:'Công ty liên quan',types:['HAS_SUBSIDIARY','HAS_ASSOCIATE','COOPERATES_WITH']},
 {id:'owners',label:'Cổ đông',types:['OWNS_SHARES']},
 {id:'events',label:'Sự kiện',types:['INVOLVES','APPOINTS','DISMISSES','RESIGNS','REQUESTS_RESIGNATION']},
];
export function projectBranches(ticker,entries,opened,limits={}){
 const center='ui:company',nodes=[{id:center,label:ticker,type:'Company',x:0,y:0}],edges=[],facts=new Map(),groups=[];
 const anchors=[[-600,-400],[600,-400],[-600,400],[600,400]];
 for(const [index,b] of BRANCHES.entries()){
  const [bx,by]=anchors[index],bid='ui:branch:'+b.id,members=[],allFacts=[];
  for(const {graph,query} of entries){
   const gid=query.graph_version_id;
   for(const e of graph.edges.filter(e=>b.types.includes(e.type))){
    const nodeId=id=>id===query.entity_id?center:JSON.stringify([b.id,gid,id]);
    const id=JSON.stringify([b.id,gid,e.id]);
    allFacts.push({mapped:{...e,id,source:nodeId(e.source),target:nodeId(e.target)},original:{edge:e,version:gid,graph}});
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
  nodes.push({id:bid,type:'Branch',label:b.label+(opened.includes(b.id)?' −':' +')+'\n'+(opened.includes(b.id)?`${shown.length} / ${members.length} bản ghi`:`${members.length} bản ghi đã tải`),x:bx,y:by-180});
  edges.push({id:bid,source:center,target:bid,ui:true});
  groups.push({id:b.id,label:b.label,total:members.length,shown:shown.length,open:opened.includes(b.id),x:bx-350,y:by-235,width:700,height:Math.max(260,Math.ceil(shown.length/3)*140+(shown.length<members.length?240:130))});
  if(!opened.includes(b.id))continue;
  const ids=new Set([center,...shown.map(n=>n.id)]);
  for(const {mapped,original} of allFacts)if(ids.has(mapped.source)&&ids.has(mapped.target)){edges.push(mapped);facts.set(mapped.id,original);}
  if(shown.length<members.length){
   nodes.push({id:'ui:more:'+b.id,type:'Branch',label:`Xem thêm ${Math.min(10,members.length-shown.length)} bản ghi +`,x:bx,y:by-50+Math.ceil(shown.length/3)*140});
  }
  shown.forEach((n,i)=>{
   nodes.push({...n,x:bx-220+(i%3)*220,y:by-50+Math.floor(i/3)*140});
   edges.push({id:bid+':'+n.id,source:bid,target:n.id,ui:true,membership:true});
  });
 }
 return {nodes,edges,facts,groups};
}

export function focusContext(projection,selectedId){
 const active=projection.nodes.some(n=>n.id===selectedId)?selectedId:null;
 const neighbors=new Set(active?[active]:[]),edgeIds=new Set();
 if(active)for(const edge of projection.edges){
  if(edge.source===active||edge.target===active){neighbors.add(edge.source);neighbors.add(edge.target);edgeIds.add(edge.id);}
 }
 return {active,neighbors,edgeIds};
}

export function paddedCamera(bounds,width,height,padding=80,maxScale=.8){
 const valid=bounds.filter(b=>[b.x,b.y,b.width,b.height].every(Number.isFinite));
 if(!valid.length||width<=0||height<=0)return null;
 const left=Math.min(...valid.map(b=>b.x)),top=Math.min(...valid.map(b=>b.y));
 const right=Math.max(...valid.map(b=>b.x+b.width)),bottom=Math.max(...valid.map(b=>b.y+b.height));
 return {position:{x:(left+right)/2,y:(top+bottom)/2},scale:Math.min(maxScale,width/(right-left+padding*2),height/(bottom-top+padding*2))};
}
