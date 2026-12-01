import test,{after} from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToString} from 'react-dom/server';
import {createServer} from 'vite';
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
