import test from 'node:test';
import assert from 'node:assert/strict';
import {projectBranches} from './branchModel.js';
const entry=(version,id='e')=>({query:{graph_version_id:version,entity_id:'company'},graph:{nodes:[{id:'company',type:'Company',label:'FPT'},{id:'p',type:'Person',label:'Người A'}],edges:[{id,source:'p',target:'company',type:'HOLDS_ROLE',attributes:{position:'Chủ tịch'},evidence_count:1}]}});
test('collapsed graph retains center and four branch controls',()=>{
 const p=projectBranches('FPT',[entry('v1')],[]);assert.equal(p.nodes.length,5);assert.equal(p.facts.size,0);
});
test('expand/collapse keeps other branches and original evidence routing intact',()=>{
 const company={query:{graph_version_id:'v3',entity_id:'company'},graph:{nodes:[{id:'company',label:'FPT',type:'Company'},{id:'sub',label:'Công ty con',type:'Company'}],edges:[{id:'sub-edge',source:'company',target:'sub',type:'HAS_SUBSIDIARY',attributes:{}}]}};
 const entries=[entry('v1'),entry('v2'),company];const initial=JSON.stringify(entries);
 const all=projectBranches('FPT',entries,['people','companies']);assert.equal(all.facts.size,3);
 const people=all.nodes.filter(n=>n.type==='Person');assert.equal(people.length,2);assert.notEqual(people[0].id,people[1].id);
 assert.deepEqual([...all.facts.values()].map(f=>f.version),['v1','v2','v3']);
 const closed=projectBranches('FPT',entries,['companies']);assert.equal(closed.facts.size,1);assert.equal(closed.nodes.some(n=>n.type==='Person'),false);
 assert.equal([...closed.facts.values()][0].edge.id,'sub-edge');assert.equal(JSON.stringify(entries),initial);
 assert.deepEqual(projectBranches('FPT',entries,['people','companies']),all);
});
test('empty sources do not manufacture business facts',()=>{assert.equal(projectBranches('VCB',[],['people']).facts.size,0);});

test('focus keeps the selected entity and direct neighbors, ignoring unrelated nodes without mutating facts',async()=>{
 const {focusContext}=await import('./branchModel.js');
 const p=projectBranches('FPT',[entry('v1')],['people']);const before=JSON.stringify(p.nodes);
 const person=p.nodes.find(n=>n.type==='Person');const focus=focusContext(p,person.id);
 assert.equal(focus.active,person.id);assert.ok(focus.neighbors.has('ui:company'));
 assert.equal(focus.neighbors.has('ui:branch:companies'),false);
 assert.ok(focus.edgeIds.size>=1);assert.equal(JSON.stringify(p.nodes),before);
 assert.equal(focusContext(p,null).active,null);assert.equal(focusContext(p,'missing').active,null);
});

test('clusters paginate source occurrences without losing original evidence or overflowing cards',()=>{
 const graph={nodes:[{id:'company',label:'FPT',type:'Company'},...Array.from({length:37},(_,i)=>({id:'p'+i,label:'Người '+i,type:'Person'}))],edges:Array.from({length:37},(_,i)=>({id:'e'+i,type:'HOLDS_ROLE',source:'p'+i,target:'company',attributes:{position:'Thành viên'},evidence_count:1}))};
 const entries=[{query:{graph_version_id:'v1',entity_id:'company'},graph}];
 const first=projectBranches('FPT',entries,['people']);assert.equal(first.facts.size,10);assert.equal(first.groups[0].total,37);assert.match(first.nodes.find(n=>n.id==='ui:more:people').label,/Xem thêm 10/);
 const more=projectBranches('FPT',entries,['people'],{people:20});assert.equal(more.facts.size,20);const all=projectBranches('FPT',entries,['people'],{people:40});assert.equal(all.nodes.some(n=>n.id==='ui:more:people'),false);
 const people=first.nodes.filter(n=>n.type==='Person');
 for(let i=0;i<people.length;i++)for(let j=i+1;j<people.length;j++)assert.ok(Math.abs(people[i].x-people[j].x)>=200||Math.abs(people[i].y-people[j].y)>=130);
 assert.equal([...more.facts.values()][19].edge.id,'e19');
 assert.equal(projectBranches('FPT',entries,[],{people:20}).facts.size,0);
});

test('camera leaves padding around the entire cluster including company context on small screens',async()=>{
 const {paddedCamera}=await import('./branchModel.js');
 const bounds=[{x:-80,y:-80,width:160,height:160},{x:250,y:-635,width:700,height:690}];
 for(const [width,height] of [[700,480],[1112,702],[1600,900]]){
  const camera=paddedCamera(bounds,width,height,96,.8);assert.ok(camera.scale<=.8);
  for(const b of bounds)for(const [x,y] of [[b.x,b.y],[b.x+b.width,b.y+b.height]]){
   const sx=(x-camera.position.x)*camera.scale+width/2,sy=(y-camera.position.y)*camera.scale+height/2;
   assert.ok(sx>0&&sx<width);assert.ok(sy>0&&sy<height);
  }
 }
 assert.equal(paddedCamera([],700,480),null);assert.equal(paddedCamera(bounds,0,0),null);
});
