import {defaultVersion} from './graphPresentation.js';

export const PROJECT_TICKERS = Object.freeze(['VCB','BID','CTG','MBB','TCB','FPT','CMG','ELC','ITD','ICT']);
// Only registry-provided tickers qualify as project roots. Names never imply a ticker.
export function projectCompanies(companies) {
  return companies.filter(c=>PROJECT_TICKERS.includes(c.ticker));
}

export const TOPICS = [
  {id:'all',label:'Tất cả liên hệ',types:null},
  {id:'people',label:'Nhân sự và chức vụ',types:['HOLDS_ROLE','FORMER_ROLE','APPOINTS','DISMISSES','RESIGNS','REQUESTS_RESIGNATION']},
  {id:'companies',label:'Công ty liên quan',types:['HAS_SUBSIDIARY','HAS_ASSOCIATE','COOPERATES_WITH']},
  {id:'owners',label:'Cổ đông và sở hữu',types:['OWNS_SHARES']},
  {id:'events',label:'Sự kiện',types:['INVOLVES','APPOINTS','DISMISSES','RESIGNS','REQUESTS_RESIGNATION']},
];
const fold=s=>String(s || '').normalize('NFD').replace(/\p{M}/gu,'').replace(/đ/g,'d').toLowerCase();
export function matchingCompanies(companies,text) {
  const q=fold(text).trim();
  return companies.filter(c=>[c.key,c.label,...c.candidates.map(x=>x.node.label)].some(v=>fold(v).includes(q)));
}
export function sourceLabel(version,index=0) {
  if(version.graph_version_id?.startsWith('fixture:'))return `Nguồn minh họa · Bản ${index+1}`;
  const type=version.serving_scope==='SOURCE_DOCUMENT_ASSERTIONS'?'Nhân sự theo tài liệu':'Quan hệ đã duyệt';
  const stamp=version.published_at && Number.isFinite(Date.parse(version.published_at))
    ? `Công bố ${new Date(version.published_at).toLocaleDateString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'})}`
    : 'Chưa rõ ngày công bố';
  return `${type} · ${stamp} · Bản ${index+1}`;
}
// Companies are merged only by an explicit ticker returned by the backend registry.
// Identical names without a ticker must remain separate identities.
export async function discoverCompanies(api,versions,signal,q='') {
  const companies=new Map(),errors=[];let next=0,truncated=false;
  async function worker(){
    while(next<versions.length){
      if(signal?.aborted)throw new DOMException('Aborted','AbortError');
      const index=next++,version=versions[index];
      try {
        const result=await api.entities({graph_version_id:version.graph_version_id,q,type:'Company',limit:50},{signal});
        if(signal?.aborted)throw new DOMException('Aborted','AbortError');
        truncated ||= Boolean(result.truncated);
        for(const node of result.items){
          if(node.type!=='Company')continue;
          const ticker=typeof node.ticker==='string' ? node.ticker.trim().toUpperCase() : '';
          const key=ticker || node.id;
          if(!companies.has(key))companies.set(key,{key,ticker,label:node.label,candidates:[]});
          const item=companies.get(key);
          if(!item.candidates.some(c=>c.version.graph_version_id===version.graph_version_id && c.node.id===node.id))item.candidates.push({node,version,index});
        }
      } catch(error){
        if(signal?.aborted || error.name==='AbortError' || [401,403].includes(error.status))throw error;
        errors.push({version:version.graph_version_id,error});
      }
    }
  }
  await Promise.all(Array.from({length:Math.min(3,versions.length)},worker));
  if(errors.length && errors.length===versions.length)throw errors[0].error;
  return {companies:[...companies.values()].sort((a,b)=>(a.ticker || a.label).localeCompare(b.ticker || b.label,'vi')),errors,truncated};
}
export function preferredCandidate(company,currentVersion=''){
  const current=company.candidates.filter(c=>c.version.graph_version_id===currentVersion);
  if(current.length===1)return current[0];
  if(company.candidates.length===1)return company.candidates[0];
  const versions=company.candidates.map(c=>c.version);
  if(new Set(versions.map(v=>v.graph_version_id)).size!==versions.length)return null;
  const selected=defaultVersion(versions);
  return company.candidates.find(c=>c.version.graph_version_id===selected) || null;
}
export function matchingEdges(graph,topic){
  const types=TOPICS.find(t=>t.id===topic)?.types;
  return types ? graph.edges.filter(e=>types.includes(e.type)) : graph.edges;
}
export function relationSentence(edge,nodes){
  const source=nodes.find(n=>n.id===edge.source)?.label || 'Đối tượng chưa rõ';
  const target=nodes.find(n=>n.id===edge.target)?.label || 'Đối tượng chưa rõ';
  const position=edge.attributes?.position;
  switch(edge.type){
    case 'HOLDS_ROLE': return `${source} giữ chức ${position || 'vụ được ghi nhận'} tại ${target}`;
    case 'FORMER_ROLE': return `${source} từng giữ chức ${position || 'vụ được ghi nhận'} tại ${target}`;
    case 'RESIGNS': return `${source} từ nhiệm${position ? ` chức ${position}`:''} tại ${target}`;
    case 'REQUESTS_RESIGNATION': return `${source} đề nghị từ nhiệm${position ? ` chức ${position}`:''} tại ${target}`;
    case 'APPOINTS': return `${source} bổ nhiệm ${target}${position ? ` giữ chức ${position}`:''}`;
    case 'DISMISSES': return `${source} miễn nhiệm ${target}${position ? ` khỏi chức ${position}`:''}`;
    case 'HAS_SUBSIDIARY': return `${target} là công ty con của ${source}`;
    case 'HAS_ASSOCIATE': return `${target} là công ty liên kết của ${source}`;
    case 'OWNS_SHARES': return `${source} sở hữu cổ phần tại ${target}`;
    case 'COOPERATES_WITH': return `${source} hợp tác với ${target}`;
    default: return `${source} có liên hệ với ${target} trong sự kiện`;
  }
}
export function topicGraph(graph,rootId,topic){
  const selected=matchingEdges(graph,topic);
  if(topic==='all')return graph;
  const parents=new Map(),depths=new Map([[rootId,0]]),queue=[rootId];
  for(const id of queue){
    if(depths.get(id)>=2)continue;
    for(const edge of graph.edges){
      const other=edge.source===id?edge.target:edge.target===id?edge.source:null;
      if(other && !depths.has(other)) {depths.set(other,depths.get(id)+1);parents.set(other,{id,edge});queue.push(other);}
    }
  }
  const wanted=new Set(selected.map(e=>e.id)),ids=new Set([rootId]);
  for(const e of selected)for(let id of [e.source,e.target]){
    ids.add(id);
    while(parents.has(id)){const p=parents.get(id);wanted.add(p.edge.id);ids.add(p.id);id=p.id;}
  }
  const selectedIds=new Set(selected.map(e=>e.id));
  return {...graph,nodes:graph.nodes.filter(n=>ids.has(n.id)),edges:graph.edges.filter(e=>wanted.has(e.id)).map(e=>({...e,contextOnly:!selectedIds.has(e.id)}))};
}

// Navigation controls are separate from graph facts and never enter evidence/counts.
export function sourceShortcuts(company,currentVersion){
  return (company?.candidates || []).filter(c=>c.version.graph_version_id!==currentVersion).map(c=>({
    id:'source-navigation:'+JSON.stringify([c.version.graph_version_id,c.node.id]),
    label:(c.version.serving_scope==='SOURCE_DOCUMENT_ASSERTIONS'?'Mở nhân sự':'Mở nguồn quan hệ')+'\nBản '+(c.index+1),
    candidate:c,
  }));
}
