import test from 'node:test';
import assert from 'node:assert/strict';
import {focusContext,pointInBranch,projectBranches} from './branchModel.js';
import {bundleGraphEdges} from './graphPresentation.js';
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

function sourceEntry(version, documentId = 'doc', role = 'Chủ tịch') {
 const result = entry(version, `edge-${version}`);
 result.graph.meta = {serving_scope:'SOURCE_DOCUMENT_ASSERTIONS'};
 const [edge] = result.graph.edges;
 edge.attributes.position = role;
 edge.evidence_preview = {document_id:documentId};
 result.graph.nodes[1].id = edge.source = `person-${version}`;
 return result;
}

test('matching personnel claims across versions count once before pagination and retain both original facts',()=>{
 const p = projectBranches('FPT',[sourceEntry('v1'),sourceEntry('v2'),sourceEntry('v3','another-doc')],['people'],{people:1});
 assert.equal(p.groups[0].total,2);
 assert.equal(p.groups[0].shown,1);
 const [person] = p.nodes.filter(node=>node.type==='Person');
 const edges=p.edges.filter(edge=>!edge.ui);
 assert.deepEqual(edges.map(edge=>edge.source),[person.id,person.id]);
 const bundle=bundleGraphEdges(edges);
 assert.equal(bundle.drawn.length,1);
 assert.deepEqual(bundle.byId.get(bundle.drawn[0].id),edges);
 assert.deepEqual([...p.facts.values()].map(fact=>[fact.version,fact.edge.id]),[['v1','edge-v1'],['v2','edge-v2']]);
});

test('different roles and ambiguous same-name people within one version stay separate',()=>{
 const first = sourceEntry('v1');
 first.graph.nodes.push({id:'other',type:'Person',label:'Người A'});
 first.graph.edges.push({...first.graph.edges[0],id:'another-edge',source:'other'});
 const p = projectBranches('FPT',[first,sourceEntry('v2'),sourceEntry('v3','doc','Phó Chủ tịch')],['people']);
 assert.equal(p.groups[0].total,4);
});

test('focus keeps direct neighbors and leaves other frames and evidence intact',()=>{
 const fixture=entry('v1');
 fixture.graph.nodes.push(...['a','b','c'].map(id=>({id,type:'Company',label:id})));
 fixture.graph.edges.push(...[['a','company','a'],['b','company','b'],['c','a','c']].map(([id,source,target])=>({id,source,target,type:'HAS_SUBSIDIARY'})));
 const p=projectBranches('FPT',[fixture],['people','companies']);
 const overview=focusContext(p,null);
 const a=p.nodes.find(node=>node.label==='a');
 const focus=focusContext(p,a.id);
 assert.equal(focus.selected,a);
 assert.equal(focus.group.id,'companies');
 assert.ok(focus.visibleNodeIds.has('ui:company'));
 assert.ok(focus.visibleNodeIds.has(p.nodes.find(node=>node.label==='c').id));
 assert.ok(focus.visibleNodeIds.has(p.nodes.find(node=>node.label==='Người A').id));
 assert.ok(focus.visibleNodeIds.has('ui:branch:companies'));
 assert.ok(!focus.visibleNodeIds.has(p.nodes.find(node=>node.label==='b').id));
 const factualIds=[...p.facts].filter(([id])=>focus.visibleEdgeIds.has(id)).map(([,fact])=>fact.edge.id);
 assert.deepEqual(factualIds,['e','a','c']);
 assert.equal(p.facts.size,4);
 assert.deepEqual(focusContext(p,null),overview);
 assert.deepEqual(focusContext(p,'missing'),overview);
 assert.deepEqual(focusContext(p,'ui:branch:people'),overview);
 assert.deepEqual(focusContext(p,'ui:company').visibleNodeIds,overview.visibleNodeIds);
 assert.deepEqual(focusContext(p,'ui:company').visibleEdgeIds,overview.visibleEdgeIds);
});

test('blank clicks restore only within the active frame',()=>{
 const group={x:100,y:200,width:300,height:100};
 assert.ok(pointInBranch(group,{x:101,y:201}));
 assert.ok(pointInBranch(group,{x:400,y:300}));
 assert.ok(!pointInBranch(group,{x:99,y:250}));
 assert.ok(!pointInBranch(group,{x:200,y:301}));
 assert.ok(!pointInBranch(null,{x:101,y:201}));
});
test('clusters paginate source occurrences without losing original evidence or overflowing cards',()=>{
 const graph={nodes:[{id:'company',label:'FPT',type:'Company'},...Array.from({length:37},(_,i)=>({id:'p'+i,label:'Người '+i,type:'Person'}))],edges:Array.from({length:37},(_,i)=>({id:'e'+i,type:'HOLDS_ROLE',source:'p'+i,target:'company',attributes:{position:'Thành viên'},evidence_count:1}))};
 const entries=[{query:{graph_version_id:'v1',entity_id:'company'},graph}];
 const first=projectBranches('FPT',entries,['people']);assert.equal(first.facts.size,10);assert.equal(first.groups[0].total,37);
 const moreControl=first.nodes.find(n=>n.id==='ui:more:people');
 assert.match(moreControl.label,/Xem thêm 10/);
 assert.equal(moreControl.branchId,'people');
 assert.ok(focusContext(first,first.nodes.find(node=>node.type==='Person').id).visibleNodeIds.has(moreControl.id));
 const more=projectBranches('FPT',entries,['people'],{people:20});assert.equal(more.facts.size,20);const all=projectBranches('FPT',entries,['people'],{people:40});assert.equal(all.nodes.some(n=>n.id==='ui:more:people'),false);
 const people=first.nodes.filter(n=>n.type==='Person');
 for(let i=0;i<people.length;i++)for(let j=i+1;j<people.length;j++)assert.ok(Math.abs(people[i].x-people[j].x)>=150||Math.abs(people[i].y-people[j].y)>=90);
 const peopleFrame=all.groups.find(group=>group.id==='people');
 const ownerFrame=all.groups.find(group=>group.id==='owners');
 const companyFrame=all.groups.find(group=>group.id==='companies');
 assert.ok(ownerFrame.y>peopleFrame.y+peopleFrame.height);
 assert.ok(companyFrame.x>peopleFrame.x+peopleFrame.width);
 for(const person of all.nodes.filter(node=>node.type==='Person')){
  assert.ok(pointInBranch(peopleFrame,{x:person.x-70,y:person.y-42}));
  assert.ok(pointInBranch(peopleFrame,{x:person.x+70,y:person.y+42}));
 }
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
