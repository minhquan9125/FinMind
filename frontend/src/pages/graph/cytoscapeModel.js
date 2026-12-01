import { compactLabel, relationLabel, relationNames } from './graphPresentation.js';

export const nodeKey = id => `node:${id}`;
export const edgeKey = id => `edge:${id}`;
const xml = value => String(value).replace(/[<>&"']/g, character => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&apos;'}[character]));

function badge(node, root) {
  const words = String(node.ticker || node.label || '?').trim().split(/\s+/u);
  const initials = node.ticker || (root && words.length === 1 ? words[0].slice(0, 5) : words.slice(-2).map(word => [...word][0]).join(''));
  const color = root ? '#ffffff' : node.type === 'Event' ? '#8060aa' : '#33659c';
  // Non-listed companies do not get an invented ticker; use a neutral building symbol.
  const symbol = !root && !node.ticker && node.type === 'Company'
    ? `<g fill="none" stroke="${color}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><rect x="30" y="25" width="36" height="48" rx="3"/><path d="M39 35h3m12 0h3M39 45h3m12 0h3M39 55h3m12 0h3M44 73V63h8v10"/></g>`
    : `<text x="48" y="49" dominant-baseline="central" text-anchor="middle" font-family="Segoe UI,Arial,sans-serif" font-weight="600" font-size="${initials.length > 3 ? 21 : 29}" fill="${color}">${xml(initials.toUpperCase())}</text>`;
  return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 96 96">${symbol}</svg>`);
}

// Renderer IDs are namespaced: some API datasets use the same ID for a node and an edge.
// originalId always points back to the unchanged API entity or source-bound relation.
export function graphElements(nodes, edges, rootId) {
  const ids = new Set(nodes.map(node => node.id));
  return [
    ...nodes.map(node => ({ group:'nodes', data:{
      id:nodeKey(node.id), originalId:node.id, kind:node.type,
      label:compactLabel(node.label || node.ticker || node.id, 23, 2),
      fullLabel:node.label || node.id, badge:badge(node, node.id === rootId),
    }, classes:node.id === rootId ? 'root' : '' })),
    ...edges.filter(edge => ids.has(edge.source) && ids.has(edge.target)).map(edge => ({ group:'edges', data:{
      id:edgeKey(edge.id), originalId:edge.id, source:nodeKey(edge.source), target:nodeKey(edge.target),
      caption:relationLabel(edge), shortCaption:relationNames[edge.type] || (edge.ui ? 'Mở nguồn' : edge.type),
    }, classes:[edge.type === 'COOPERATES_WITH' ? 'collaboration' : '', edge.ui || edge.contextOnly ? 'context' : ''].join(' ') })),
  ];
}

export const graphStyles = [
  { selector:'node', style:{
    width:58, height:58, shape:'ellipse', 'background-color':'#f1f6fc',
    'border-width':1.5, 'border-color':'#afc4dd',
    'background-image':'data(badge)', 'background-width':'100%', 'background-height':'100%',
    label:'data(label)', color:'#29435f', 'font-family':'Inter, Segoe UI, sans-serif',
    'font-size':14, 'font-weight':500, 'text-wrap':'wrap', 'text-max-width':165,
    'text-valign':'bottom', 'text-margin-y':11, 'text-background-color':'#ffffff',
    'text-background-opacity':.94, 'text-background-padding':3, 'text-background-shape':'roundrectangle',
    'overlay-opacity':0,
  }},
  { selector:'node[kind = "Company"]', style:{shape:'roundrectangle', 'background-color':'#edf4ff', 'border-color':'#a2c1ec'} },
  { selector:'node[kind = "Event"]', style:{shape:'diamond', 'background-color':'#f5f0fb', 'border-color':'#c4b2dc'} },
  { selector:'node.root', style:{width:82, height:82, shape:'roundrectangle', 'background-color':'#2166d8', 'border-color':'#2166d8', 'border-width':0, 'font-size':16, 'font-weight':700, color:'#194b86'} },
  { selector:'edge', style:{
    width:1.5, 'line-color':'#bbcce0', 'target-arrow-color':'#a3bad4', 'target-arrow-shape':'triangle',
    'arrow-scale':.75, 'curve-style':'bezier', 'control-point-step-size':48,
    'line-opacity':.85, 'overlay-opacity':0, 'font-family':'Inter, Segoe UI, sans-serif',
    'font-size':11, color:'#47698e', 'text-wrap':'wrap', 'text-max-width':190,
    'text-background-color':'#ffffff', 'text-background-opacity':1, 'text-background-padding':5,
    'text-background-shape':'roundrectangle', 'text-rotation':'none', 'text-margin-y':-12,
  }},
  { selector:'edge.collaboration', style:{'target-arrow-shape':'none'} },
  { selector:'edge.context', style:{'line-style':'dashed', 'line-color':'#c4d0df', 'target-arrow-shape':'none'} },
  { selector:'.muted', style:{opacity:.18} },
  { selector:'node.active, node.hovered', style:{'border-width':3, 'border-color':'#2166d8', 'background-color':'#e6efff', 'z-index':10} },
  { selector:'node.root.active, node.root.hovered', style:{'background-color':'#174fae', 'border-color':'#97b9ee'} },
  { selector:'edge.active, edge.hovered', style:{width:2.5, 'line-color':'#367bd6', 'target-arrow-color':'#367bd6', 'z-index':9} },
  { selector:'edge.active', style:{label:'data(shortCaption)'} },
  { selector:'edge.hovered', style:{label:''} },
];
