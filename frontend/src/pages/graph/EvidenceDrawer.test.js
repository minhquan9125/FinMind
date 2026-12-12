import test,{after} from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToString} from 'react-dom/server';
import {createServer} from 'vite';
import * as presentation from './graphPresentation.js';
const server=await createServer({server:{middlewareMode:true},appType:'custom'});
after(()=>server.close());
const {default:EvidenceDrawer}=await server.ssrLoadModule('/src/pages/graph/EvidenceDrawer.jsx');
const detail={relation:{source:{label:'FPT'},target:{label:'Nguyễn Văn Khoa'},temporal:{},review:{}},evidence:[]};
const selected={version:'v1',edge:{type:'APPOINTS',attributes:{position:'Tổng Giám đốc'}}};
const render=props=>renderToString(React.createElement(EvidenceDrawer,{Evidence:()=>null,onClose:()=>{},...props}));
test('closing completed evidence renders nothing even when old detail remains',()=>{
 assert.match(render({selected,detail}),/Nguyễn Văn Khoa/);
 assert.equal(render({selected:null,detail}),'');
});
test('closing pending and failed evidence never dereferences cleared selection',()=>{
 assert.match(render({selected,detail:null}),/Đang tải/);
 assert.equal(render({selected:null,detail:null}),'');
 assert.equal(render({selected:null,detail,error:'failed'}),'');
});

test('combined evidence displays an identical original excerpt once and preserves distinct excerpts and source IDs',()=>{
 const item = {document_id:'doc',document_version:'revision',chunk_id:'derived-a',quote:'First excerpt',locator:{reconstruction:{source_chunk_id:'original'}}};
 const alternate = {...item,chunk_id:'derived-b'};
 const distinct = {...item,chunk_id:'derived-c',quote:'Another excerpt'};
 const first = {...detail,meta:{graph_version_id:'v1'},relation:{...detail.relation,id:'r1'},evidence:[item]};
 const second = {...detail,meta:{graph_version_id:'v2'},relation:{...detail.relation,id:'r2'},evidence:[alternate,distinct]};
 const combined = presentation.combineRelationDetails([first,second]);
 assert.deepEqual(combined.evidence,[item,distinct]);
 assert.deepEqual(combined.sourceRelations.map(source=>[source.graph_version_id,source.relation_id,source.chunk_ids]),[
  ['v1','r1',['derived-a']],['v2','r2',['derived-b','derived-c']],
 ]);
 assert.match(render({selected,detail:combined}),/derived-b/);
});
