import test from 'node:test';
import assert from 'node:assert/strict';
import {restoreDrawerFocus} from './drawerFocus.js';
test('closing a drawer restores focus without moving the page',()=>{
 const calls=[];restoreDrawerFocus({isConnected:true,focus:options=>calls.push(options)});
 assert.deepEqual(calls,[{preventScroll:true}]);
});
test('removed trigger elements are not focused on close',()=>{
 restoreDrawerFocus({isConnected:false,focus:()=>{throw Error('detached');}});restoreDrawerFocus(null);
});
