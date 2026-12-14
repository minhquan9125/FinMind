import test from 'node:test';
import assert from 'node:assert/strict';
import cytoscape from 'cytoscape';
import { edgeKey, graphElements, graphStyles, nodeKey } from './cytoscapeModel.js';

test('2D company logos use intrinsic dimensions and fit within the node', () => {
  const companies = [
    { id:'fpt', type:'Company', label:'FPT', ticker:'FPT' },
    { id:'mbb', type:'Company', label:'MBB', ticker:'MBB' },
    { id:'unknown', type:'Company', label:'Unknown' },
  ];
  const cy = cytoscape({ headless:true, styleEnabled:true, style:graphStyles,
    elements:graphElements(companies, [], 'fpt') });
  try {
    for (const id of ['fpt', 'mbb']) {
      const node = cy.getElementById(nodeKey(id));
      assert.ok(node.hasClass('verified-image'));
      assert.equal(node.style('background-width'), 'auto');
      assert.equal(node.style('background-height'), 'auto');
      assert.equal(node.style('background-fit'), 'contain');
    }
    assert.equal(cy.getElementById(nodeKey('unknown')).style('background-width'), '100%');
  } finally {
    cy.destroy();
  }
});

test('all factual relationships render uniformly on connecting edges and never under entity names', () => {
  const nodes = [
    { id:'bid', type:'Company', label:'BID', ticker:'BID' },
    { id:'hana', type:'Company', label:'KEB Hana Bank, Co.,Ltd.' },
    { id:'nhnn', type:'Company', label:'Ngân hàng Nhà nước Việt Nam (SBV)' },
    { id:'vcb', type:'Company', label:'VCB', ticker:'VCB' },
    { id:'person', type:'Person', label:'Trần Lục Lang' },
  ];
  const edges = [
    { id:'e1', source:'hana', target:'bid', type:'OWNS_SHARES' },
    { id:'e2', source:'nhnn', target:'bid', type:'OWNS_SHARES' },
    { id:'e3', source:'nhnn', target:'vcb', type:'OWNS_SHARES' },
    { id:'e4', source:'person', target:'bid', type:'OWNS_SHARES' },
    { id:'e5', source:'person', target:'vcb', type:'HOLDS_ROLE', attributes:{ position:'Thành viên HĐQT' } },
  ];
  const cy = cytoscape({ headless:true, styleEnabled:true, style:graphStyles,
    elements:graphElements(nodes, edges, 'bid') });
  try {
    for (const n of nodes) {
      const label = cy.getElementById(nodeKey(n.id)).data('label');
      assert.ok(!label.includes('Sở hữu cổ phần'), `node ${n.id} must not glue relation under entity name`);
      assert.ok(!label.includes('Thành viên HĐQT'), `node ${n.id} must not glue role under entity name`);
    }
    for (const id of ['e1', 'e2', 'e3', 'e4']) {
      const edge = cy.getElementById(edgeKey(id));
      assert.ok(edge.hasClass('edge-label'));
      assert.equal(edge.style('label'), 'Sở hữu cổ phần');
    }
    const roleEdge = cy.getElementById(edgeKey('e5'));
    assert.ok(roleEdge.hasClass('edge-label'));
    assert.equal(roleEdge.style('label'), 'Thành viên HĐQT');
  } finally {
    cy.destroy();
  }
});
