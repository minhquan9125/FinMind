import { isEventRelation, relationLabel } from './graphPresentation.js';

const ringCapacity = 12;

export function spatialLayout(nodes, edges, rootId) {
  const neighbors = new Map(nodes.map(node => [node.id, []]));
  for (const { source, target } of edges) {
    neighbors.get(source)?.push(target);
    neighbors.get(target)?.push(source);
  }

  const groups = [];
  const byId = new Map(nodes.map(node => [node.id,node]));
  const root = neighbors.has(rootId) ? rootId : nodes[0]?.id;
  if (!root) return new Map();

  const positions = new Map([[root, [0, 0, 0]]]);
  const seen = new Set([root]);
  let frontier = [root];
  while (frontier.length) {
    const next = [];
    for (const id of frontier) {
      for (const neighbor of neighbors.get(id) || []) {
        if (seen.has(neighbor) || !neighbors.has(neighbor)) continue;
        seen.add(neighbor);
        next.push(neighbor);
      }
    }
    if (next.length) groups.push(next);
    frontier = next;
  }
  const detached = nodes.filter(node => !seen.has(node.id)).map(node => node.id);
  if (detached.length) groups.push(detached);

  const direct = groups[0] || [];
  if (direct.length > 10 && groups.length === 1) {
    const people = direct.filter(id => byId.get(id).type === 'Person');
    const others = direct.filter(id => byId.get(id).type !== 'Person');
    const half = Math.ceil(direct.length / 2);
    // Keep people and companies on consistent sides when both groups fit.
    const splitByType = people.length > 0 && others.length > 0 && Math.max(people.length, others.length) <= half + 2;
    const sides = splitByType ? [people, others] : [direct.slice(0, half), direct.slice(half)];
    sides.forEach((side, sideIndex) => {
      const columns = Math.ceil(side.length / 5);
      const rows = Math.ceil(side.length / columns);
      side.forEach((id, index) => {
        const column = Math.floor(index / rows);
        const row = index % rows;
        const rowCount = Math.min(rows, side.length - column * rows);
        positions.set(id, [
          (sideIndex ? 1 : -1) * (4.0 + column * 4.2),
          ((rowCount - 1) / 2 - row) * 2.3,
          column * -0.6 + Math.sin(index) * 0.25,
        ]);
      });
    });
    return positions;
  }

  let ring = 0;
  for (const group of groups) {
    for (let first = 0; first < group.length; first += ringCapacity) {
      const members = group.slice(first, first + ringCapacity);
      const radius = 4.7 + ring * 3.3;
      members.forEach((id, index) => {
        const angle = Math.PI * (0.42 + ring * 0.15) + index * 2 * Math.PI / members.length;
        positions.set(id, [
          Math.cos(angle) * radius * 1.68,
          Math.sin(angle) * radius * 0.88,
          Math.sin(index * 2.4 + ring) * 0.9 + ring * 0.45,
        ]);
      });
      ring++;
    }
  }
  return positions;
}

export function relationshipLabels(edges, rootId, selectedNodeId, selectedEdgeId) {
  const meaningful = edges.filter(edge => !edge.ui && !edge.contextOnly);
  if (meaningful.length <= 10) return new Set(meaningful.map(edge => edge.id));
  const related = id => selectedNodeId && (id.source === selectedNodeId || id.target === selectedNodeId);
  const toRoot = edge => edge.source === rootId || edge.target === rootId;
  const ordered = [
    ...meaningful.filter(edge => edge.id === selectedEdgeId),
    ...meaningful.filter(related),
    ...meaningful.filter(isEventRelation),
    ...meaningful.filter(edge => toRoot(edge) && ['HOLDS_ROLE','FORMER_ROLE','APPOINTS','DISMISSES','RESIGNS','REQUESTS_RESIGNATION'].includes(edge.type)),
    ...meaningful.filter(toRoot),
  ];
  return new Set([...new Set(ordered.map(edge => edge.id))].slice(0, 10));
}

export function spatialRelationLabel(edge) {
  if (edge.ui) return 'Mở nguồn';
  return relationLabel(edge);
}
