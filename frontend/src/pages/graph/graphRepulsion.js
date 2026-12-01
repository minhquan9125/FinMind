import { forceCollide, forceSimulation } from 'd3-force';

export function collisionRadius(position, box, gap = 6) {
  const horizontal = Math.max(position.x - box.x1, box.x2 - position.x);
  const vertical = Math.max(position.y - box.y1, box.y2 - position.y);
  return Math.hypot(horizontal, vertical) + gap;
}

export function collisionSimulation(nodes) {
  return forceSimulation(nodes).stop().velocityDecay(.78).alphaDecay(.055).alphaMin(.008)
    .force('collision', forceCollide(node => node.radius).strength(.3).iterations(2))
    .force('speedLimit', () => {
      // Bound each nudge even when a node is dropped directly onto another node.
      for (const node of nodes) {
        const speed = Math.hypot(node.vx, node.vy);
        if (speed > 18) {node.vx *= 18 / speed;node.vy *= 18 / speed;}
      }
    });
}

// fCoSE handles the overall layout. This short-lived collision simulation handles
// manual dragging, including the visible name below each node. No idle render loop.
export function installGraphRepulsion(cy, reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
  let simulation = null, items = [], dragged = null, pendingFrame = null;
  function cancel() {
    simulation?.stop(); simulation = null; items = []; dragged = null;
    cancelAnimationFrame(pendingFrame); pendingFrame = null;
  }
  function collect() {
    return cy.nodes().filter(node => node.visible()).map(node => {
      const position = node.position();
      return {id:node.id(), x:position.x, y:position.y,
        radius:collisionRadius(position, node.boundingBox({includeLabels:true, includeOverlays:false})),
        ...(node.hasClass('root') ? {fx:position.x, fy:position.y} : {})};
    });
  }
  function paint() {
    if (cy.destroyed()) return;
    cy.batch(() => {
      for (const item of items) {
        const node = cy.getElementById(item.id);
        if (!node.length || node.grabbed()) continue;
        const current = node.position();
        if (Math.abs(current.x-item.x) + Math.abs(current.y-item.y) > .05) node.position({x:item.x,y:item.y});
      }
    });
  }
  function settle() {
    cancel(); items = collect();
    simulation = collisionSimulation(items);
    simulation.tick(120); paint();
    simulation.stop();
  }
  function grab(event) {
    cancel(); items = collect();
    dragged = items.find(item => item.id === event.target.id());
    if (!dragged) return;
    dragged.fx = dragged.x; dragged.fy = dragged.y;
    simulation = collisionSimulation(items).on('tick', paint);
  }
  function drag(event) {
    if (!dragged || !simulation) return;
    const position = event.target.position();
    dragged.fx = position.x; dragged.fy = position.y;
    dragged.x = position.x; dragged.y = position.y;
    if (reducedMotion()) {
      if (pendingFrame === null) pendingFrame = requestAnimationFrame(() => {
        pendingFrame = null; simulation?.alpha(.3).tick(24); paint();
      });
    } else simulation.alpha(.25).restart();
  }
  function release() {
    if (!simulation) return;
    // Preserve the dropped position; move its neighbors out of its way.
    if (reducedMotion()) {simulation.alpha(.3).tick(120);paint();simulation.stop();}
    else simulation.alpha(.2).restart();
    dragged = null;
  }
  cy.on('grab', 'node', grab);
  cy.on('drag', 'node', drag);
  cy.on('free', 'node', release);
  return {cancel, settle, destroy() {
    cancel(); cy.off('grab','node',grab);cy.off('drag','node',drag);cy.off('free','node',release);
  }};
}

export function placeGraphLabel(anchor, size, viewport, obstacles = []) {
  const padding = 10;
  const clamp = (value, max) => Math.max(padding, Math.min(value, Math.max(padding, max-padding)));
  const candidates = [];
  for (const gap of [18, 46, 86, 136, 200]) {
    candidates.push(
      {x:anchor.x+gap,y:anchor.y-size.height/2},
      {x:anchor.x-size.width-gap,y:anchor.y-size.height/2},
      {x:anchor.x-size.width/2,y:anchor.y-size.height-gap},
      {x:anchor.x-size.width/2,y:anchor.y+gap},
    );
  }
  const ranked = candidates.map(point => {
    const x=clamp(point.x,viewport.width-size.width), y=clamp(point.y,viewport.height-size.height);
    const overlap=obstacles.reduce((total,box) => total +
      Math.max(0,Math.min(x+size.width,box.x2+8)-Math.max(x,box.x1-8))*
      Math.max(0,Math.min(y+size.height,box.y2+8)-Math.max(y,box.y1-8)),0);
    const distance=Math.hypot(x+size.width/2-anchor.x,y+size.height/2-anchor.y);
    return {x,y,score:overlap*1000+distance};
  });
  return ranked.sort((a,b)=>a.score-b.score)[0];
}
