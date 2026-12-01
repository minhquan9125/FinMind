import { useEffect, useMemo, useRef } from 'react';
import GraphViewport from './GraphViewport.jsx';
import KnowledgeNetwork from './KnowledgeNetwork.jsx';
import { bundleGraphEdges, connectedNodeIds } from './graphPresentation.js';

export default function GraphCanvas({ nodes, edges, rootId, visibleNodeIds, visibleEdgeCount,
  focusedNodeId, selectedEdgeId, selectedNodeId, sourceLinks = [], onSourceSelect,
  fixture = false, viewKey = rootId, onNodeSelect, onEdgeSelect, onClearSelection, frameVersion = 0 }) {
  const network = useRef(null);
  const bundles = useMemo(() => bundleGraphEdges(edges), [edges]);
  const focusedNode = nodes.find(node => node.id === focusedNodeId);
  const networkNodes = useMemo(() => [...nodes, ...sourceLinks.map(link => ({...link, type:'Company'}))], [nodes, sourceLinks]);
  const networkEdges = useMemo(() => [...bundles.drawn, ...sourceLinks.map(link => ({
    id:link.id+':link', source:rootId, target:link.id, type:'SOURCE', ui:true,
  }))], [bundles, sourceLinks, rootId]);
  const shown = useMemo(() => focusedNodeId ? connectedNodeIds(focusedNodeId, edges) : new Set([
    ...(visibleNodeIds || nodes.map(node => node.id)), ...sourceLinks.map(link => link.id),
  ]), [focusedNodeId, edges, visibleNodeIds, nodes, sourceLinks]);
  const shownEdges = useMemo(() => focusedNodeId ? new Set(edges.filter(edge => edge.source === focusedNodeId || edge.target === focusedNodeId).map(edge => edge.id)) : undefined, [edges, focusedNodeId]);
  const canonicalEdge = bundles.byId.get(selectedEdgeId)?.[0]?.id;
  useEffect(() => {network.current?.frame();}, [frameVersion]);
  function selectNode(id) {
    const shortcut = sourceLinks.find(link => link.id === id);
    if (shortcut) onSourceSelect?.(shortcut.candidate);
    else if (id === selectedNodeId) onClearSelection?.();
    else onNodeSelect?.(id);
  }
  function selectEdge(id) {
    const shortcut = sourceLinks.find(link => link.id+':link' === id);
    if (shortcut) onSourceSelect?.(shortcut.candidate);
    else onEdgeSelect?.(id);
  }
  return <GraphViewport focusLabel={focusedNode && `Liên hệ trực tiếp · ${focusedNode.label}`}
    overview={fixture ? 'Dữ liệu minh họa' : `${visibleNodeIds?.length ?? nodes.length} đối tượng · ${visibleEdgeCount ?? edges.length} quan hệ đang hiển thị`}
    frameLabel="Căn toàn bộ" onFrame={() => network.current?.frame()}
    onZoom={factor => network.current?.zoom(factor)} onRestore={onClearSelection}>
    <KnowledgeNetwork ref={network} nodes={networkNodes} edges={networkEdges} rootId={rootId}
      visibleNodeIds={shown} visibleEdgeIds={shownEdges} selectedNodeId={focusedNodeId || selectedNodeId} selectedEdgeId={canonicalEdge}
      viewKey={viewKey} onNodeSelect={selectNode} onEdgeSelect={selectEdge} onClearSelection={onClearSelection}/>
  </GraphViewport>;
}
