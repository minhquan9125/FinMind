import Drawer from '../../shared/ui/Drawer.jsx';
import {relationLabel} from './graphPresentation.js';

export default function EvidenceDrawer({selected,detail,error,onClose,Evidence}){
 // Children are evaluated before Drawer can check open. Guard the entire subtree.
 if(!selected)return null;
 return <Drawer open title="Bằng chứng của quan hệ" onClose={onClose}>
  {error ? <p role="alert">{error}</p> : !detail ? <p>Đang tải bằng chứng…</p> : <>
   <h3>{detail.relation.source.label} → {detail.relation.target.label}</h3>
   <p>{relationLabel(selected.edge)}</p>
   {detail.missingSources > 0 && <p role="status">Chưa tải được bằng chứng từ {detail.missingSources} bản ghi nguồn.</p>}
   {detail.evidence.map((item,index)=><Evidence key={index} item={item}/>)}
   <details><summary>Phiên nguồn và thời gian</summary>
    <pre className="whitespace-pre-wrap break-all">{JSON.stringify(detail.sourceRelations || {
     graph_version_id:selected.version,temporal:detail.relation.temporal,review:detail.relation.review,
    },null,2)}</pre>
   </details>
  </>}
 </Drawer>;
}
