import test from 'node:test';
import assert from 'node:assert/strict';
import cytoscape from 'cytoscape';
import { graphElements, graphStyles, nodeKey } from './cytoscapeModel.js';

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
