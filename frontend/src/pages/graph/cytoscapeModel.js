import { compactLabel, isEventRelation, isPersonnelRelation, relationLabel, relationNames, relationTag, showsEntitySubtitle } from './graphPresentation.js';
import { graphImages } from './graphImages.js';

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
  const entities = new Map(nodes.map(node => [node.id,node]));
  const images = graphImages(nodes, edges);
  const attached = new Map();
  const inlineEdges = new Set();
  for (const edge of edges) {
    if (edge.ui || edge.contextOnly || !entities.has(edge.source) || !entities.has(edge.target)) continue;
    const leaf = edge.source === rootId ? edge.target : edge.target === rootId ? edge.source : null;
    if (!leaf || attached.has(leaf) || !showsEntitySubtitle(entities.get(leaf),edge)) continue;
    attached.set(leaf, relationTag(edge));
    inlineEdges.add(edge.id);
  }
  return [
    ...nodes.map(node => ({ group:'nodes', data:{
      id:nodeKey(node.id), originalId:node.id, kind:node.type,
      label:[compactLabel(node.label || node.ticker || node.id, 23, 2), attached.get(node.id)].filter(Boolean).join('\n'),
      fullLabel:node.label || node.id, badge:images.get(node.id) || badge(node, node.id === rootId),
    }, classes:[node.id === rootId ? 'root' : '', images.has(node.id) ? 'verified-image' : ''].join(' ') })),
    ...edges.filter(edge => entities.has(edge.source) && entities.has(edge.target)).map(edge => ({ group:'edges', data:{
      id:edgeKey(edge.id), originalId:edge.id, source:nodeKey(edge.source), target:nodeKey(edge.target),
      caption:relationLabel(edge), shortCaption:edge.ui ? 'Mở nguồn' : relationNames[edge.type] || edge.type,
    }, classes:[
      edge.type === 'COOPERATES_WITH' ? 'collaboration' : '',
      edge.ui || edge.contextOnly ? 'context' : '',
      isEventRelation(edge) ? 'event-relation' : isPersonnelRelation(edge) ? 'personnel' : '',
      !edge.ui && !edge.contextOnly && !inlineEdges.has(edge.id) ? 'edge-label' : '',
    ].join(' ') })),
  ];
}

export const graphStyles = [
  { selector:'node', style:{
    width:60, height:60, shape:'ellipse', 'background-color':'#e8f7f6',
    'border-width':1.8, 'border-color':'#7fb8b7',
    'background-image':'data(badge)', 'background-width':'100%', 'background-height':'100%',
    label:'data(label)', color:'#29435f', 'font-family':'Inter, Segoe UI, sans-serif',
    'font-size':15, 'font-weight':600, 'text-wrap':'wrap', 'text-max-width':173,
    'text-valign':'bottom', 'text-margin-y':9, 'text-background-color':'#ffffff',
    'text-background-opacity':1, 'text-background-padding':5, 'text-background-shape':'roundrectangle',
    'text-border-color':'#dde7f1', 'text-border-width':1, 'text-border-opacity':1,
    'overlay-opacity':0,
  }},
  { selector:'node[kind = "Company"]', style:{shape:'roundrectangle', 'background-color':'#edf4ff', 'border-color':'#a2c1ec'} },
  { selector:'node[kind = "Event"]', style:{shape:'diamond', 'background-color':'#f5f0fb', 'border-color':'#c4b2dc'} },
  { selector:'node.root', style:{width:82, height:82, shape:'roundrectangle', 'background-color':'#2166d8', 'border-color':'#2166d8', 'border-width':0, 'font-size':16, 'font-weight':700, color:'#194b86'} },
  { selector:'node.verified-image[kind = "Company"]', style:{
    // Cytoscape applies contain after setting the image dimensions.
    'background-color':'#ffffff', 'background-width':'auto', 'background-height':'auto', 'background-fit':'contain',
  } },
  { selector:'node.verified-image[kind = "Person"]', style:{
    'background-color':'#ffffff', 'background-fit':'cover',
  } },
  { selector:'node.verified-image[kind = "Event"]', style:{
    shape:'roundrectangle', 'background-color':'#ffffff', 'background-fit':'cover', 'border-color':'#9f7aea', 'border-width':2.2,
  } },
  { selector:'node.root.verified-image', style:{'border-width':2.6,'border-color':'#3a7cce'} },
  { selector:'edge', style:{
    width:1.9, 'line-color':'#729bc9', 'target-arrow-color':'#547eb0', 'target-arrow-shape':'triangle',
    'arrow-scale':.95, 'curve-style':'bezier', 'control-point-step-size':48,
    'line-opacity':.85, 'overlay-opacity':0, 'font-family':'Inter, Segoe UI, sans-serif',
    'font-size':11, color:'#47698e', 'text-wrap':'wrap', 'text-max-width':190,
    'text-background-color':'#ffffff', 'text-background-opacity':1, 'text-background-padding':5,
    'text-background-shape':'roundrectangle', 'text-rotation':'none', 'text-margin-y':-12,
  }},
  { selector:'edge.event-relation', style:{'line-color':'#9877b6','target-arrow-color':'#76549a',color:'#633988'} },
  { selector:'edge.personnel', style:{'line-color':'#68a49f', 'target-arrow-color':'#377f7a'} },
  { selector:'edge.collaboration', style:{'line-color':'#429c95', 'target-arrow-shape':'none'} },
  { selector:'edge.context', style:{'line-style':'dashed', 'line-color':'#c4d0df', 'target-arrow-shape':'none'} },
  { selector:'.muted', style:{opacity:.18} },
  { selector:'node.active, node.hovered', style:{'border-width':3, 'border-color':'#2166d8', 'background-color':'#e6efff', 'z-index':10} },
  { selector:'node.root.active, node.root.hovered', style:{'background-color':'#174fae', 'border-color':'#97b9ee'} },
  { selector:'edge.active, edge.hovered', style:{width:2.5, 'line-color':'#367bd6', 'target-arrow-color':'#367bd6', 'z-index':9} },
  { selector:'edge.edge-label', style:{label:'data(shortCaption)'} },
  { selector:'edge.active', style:{label:'data(caption)'} },
  { selector:'node.root.verified-image.active, node.root.verified-image.hovered', style:{'background-color':'#ffffff','border-color':'#1565ca'} },
  { selector:'edge.hovered', style:{label:''} },
];
