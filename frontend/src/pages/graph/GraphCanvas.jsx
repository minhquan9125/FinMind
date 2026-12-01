import { useEffect, useId, useMemo, useRef, useState } from "react";
import NeoVis from "neovis.js";
import GraphViewport from "./GraphViewport.jsx";
import { playGraphFlow } from "./graphFlow.js";
import { defaultGraphPositions } from "./graphModel.js";
import { bundleGraphEdges, compactLabel, connectedNodeIds, displayDate, graphEdgeCurve, graphTooltip, groupGraphEdges, relationLabel, settleGraphNodes, watchGraphSize } from "./graphPresentation.js";
import { graphEdgeAppearance, graphNodeAppearance, graphStyle } from "./graphTypes.js";

function canvasNodeLabel(node) {
  return node.ticker || node.aliases?.find(alias => /^[A-Z0-9.-]{2,12}$/.test(alias)) || compactLabel(node.label, 17, 2);
}
function edgeLabel(edge) {
  const time = edge.temporal || {};
  const period = time.as_of ? displayDate(time.as_of) : (time.valid_from || time.valid_to ? `${time.valid_from ? displayDate(time.valid_from) : "…"} → ${time.valid_to ? displayDate(time.valid_to) : "…"}` : "");
  return `${relationLabel(edge)}${period ? "\n" + period : ""}`;
}
export default function GraphCanvas({ nodes, edges, rootId, visibleNodeIds, visibleEdgeCount, focusedNodeId, selectedEdgeId, selectedNodeId, sourceLinks = [], onSourceSelect, fixture = false, viewKey = rootId, onNodeSelect, onEdgeSelect, onClearSelection, frameVersion = 0 }) {
  const id = "neo4j-graph-" + useId().replace(/:/g, "");
  const containerRef = useRef(null), graphRef = useRef(null);
  const savedView = useRef(null);
  const framedVersion = useRef(frameVersion);
  const visibility = useRef({ visibleNodeIds, focusedNodeId });
  visibility.current = { visibleNodeIds, focusedNodeId };
  const callbacks = useRef({ onNodeSelect, onEdgeSelect, onSourceSelect, onClearSelection });
  const navigation=useRef(sourceLinks);navigation.current=sourceLinks;
  const selection = useRef(selectedEdgeId); selection.current = selectedEdgeId;
  const selectedNode = useRef(selectedNodeId); selectedNode.current=selectedNodeId;
  callbacks.current = { onNodeSelect, onEdgeSelect, onSourceSelect, onClearSelection };
  const [renderError, setRenderError] = useState("");
  const stopFlow = useRef(null);
  const focusedNode = nodes.find(node => node.id === focusedNodeId);
  const bundles = useMemo(() => bundleGraphEdges(edges), [edges]);
  function syncFlow() {
    stopFlow.current?.();
    const viz = graphRef.current;
    const focusId = visibility.current.focusedNodeId;
    stopFlow.current = viz?.network && focusId ? playGraphFlow(viz.network, viz.edges.get(), focusId) : null;
  }
  function applyVisibility(viz) {
    if (!viz?.network || !viz.nodes.length) return;
    const { visibleNodeIds, focusedNodeId } = visibility.current;
    const shown = focusedNodeId ? connectedNodeIds(focusedNodeId, edges) : new Set([
      ...(visibleNodeIds || nodes.map(node => node.id)), ...navigation.current.map(link => link.id),
    ]);
    viz.nodes.update(nodes.map(node => ({ id: node.id, hidden: !shown.has(node.id),
      title: node.id === focusedNodeId ? "" : graphTooltip(node.label),
      ...graphNodeAppearance(node.type, { root: node.id === rootId, selected: node.id === focusedNodeId,
        related: Boolean(focusedNodeId && shown.has(node.id)) }),
    })));
    viz.nodes.update(navigation.current.map(link => ({ id: link.id, hidden: !shown.has(link.id) })));
    viz.edges.update(viz.edges.get().map(edge => ({
      id: edge.id,
      ...graphEdgeAppearance({ focused: Boolean(focusedNodeId && (edge.from === focusedNodeId || edge.to === focusedNodeId)),
        control: Boolean(edge.dashes), collaboration: edge.arrows?.to?.enabled === false }),
      hidden: !shown.has(edge.from) || !shown.has(edge.to) ||
        Boolean(focusedNodeId && edge.from !== focusedNodeId && edge.to !== focusedNodeId),
    })));
    viz.network.redraw();
  }
  useEffect(() => {
    let disposed = false;
    let settleTimer;
    let stopExpansion = () => {};
    setRenderError("");
    const positions = defaultGraphPositions(nodes, edges, rootId);
    const previousView = savedView.current?.key === viewKey ? savedView.current : null;
    const grouped = groupGraphEdges(bundles.drawn);
    // dataFunction disables Neovis's Bolt driver. Public datasets receive only
    // the existing API result; original entity/relation IDs stay unchanged.
    const viz = new NeoVis({
      containerId: id, dataFunction: () => [], groupAsLabel: false,
      visConfig: {
        autoResize: true,
        layout: { improvedLayout: false },
        nodes: { margin: 8, size: 24, chosen: false, widthConstraint: { maximum: 125 },
          font: { size: graphStyle.nodeFontSize, face: graphStyle.font, color: graphStyle.text, multi: false, strokeWidth: 0 } },
        edges: { ...graphEdgeAppearance(), selectionWidth: 1,
          arrows: { to: { enabled: true, scaleFactor: 0.65 } },
          font: { size: graphStyle.edgeFontSize, face: graphStyle.font, color: graphStyle.edgeText, align: "horizontal", strokeWidth: 4, strokeColor: graphStyle.background } },
        interaction: { hover: true, tooltipDelay: 180, dragNodes: true, dragView: true, zoomView: true, multiselect: false, selectConnectedEdges: false },
        physics: { enabled: false, solver: "forceAtlas2Based",
          forceAtlas2Based: { gravitationalConstant: -65, centralGravity: 0,
            springLength: 230, springConstant: 0.035, damping: 0.65, avoidOverlap: 1 },
          stabilization: { enabled: false }, minVelocity: 0.5 },
      },
    });
    let destroyed = false;
    function disposeNetwork() {
      const network = viz.network;
      if (!network || destroyed) return;
      network.destroy();
      // Neovis 2.1 schedules stopSimulation 10s after rendering without a
      // destroy API to cancel it. Keep that delayed call safe after unmount.
      network.stopSimulation = () => {};
      destroyed = true;
    }
    graphRef.current = viz;
    viz.registerOnEvent("completed", () => {
      if (disposed) { disposeNetwork(); return; }
      const baseIds = visibility.current.visibleNodeIds;
      viz.nodes.add(nodes.map(node => ({
        id: node.id, hidden: baseIds ? !baseIds.includes(node.id) : false,
        label: canvasNodeLabel(node),
        margin: node.id === rootId ? 13 : 8,
        ...(node.type === "Person" ? { widthConstraint: { maximum: node.id === rootId ? 172 : 138 } } : {}),
        ...graphNodeAppearance(node.type, { root: node.id === rootId }),
        ...(previousView?.positions[node.id] || positions.get(node.id)), fixed: false,
      })));
      const links=navigation.current;
      const left=Math.min(0,...[...positions.values()].map(p=>p.x))-260;
      viz.nodes.add(links.map((link,i)=>({id:link.id,label:link.label,...graphNodeAppearance("Branch"),
        title:graphTooltip('Chuyển nguồn dữ liệu'),
        font:{color:graphStyle.selection,size:graphStyle.nodeFontSize},
        widthConstraint:{minimum:140,maximum:180},heightConstraint:{minimum:50},
        x:left,y:(i-(links.length-1)/2)*160,fixed:true})));
      viz.edges.add(links.map(link=>({id:link.id+':link',from:rootId,to:link.id,dashes:true,
        arrows:{to:{enabled:false}},color:{color:graphStyle.control},label:'Chuyển nguồn',
        font:{size:graphStyle.edgeFontSize,color:graphStyle.control},smooth:false})));
      viz.edges.add(bundles.drawn.map(edge => {
        const group = grouped.get(edge.id);
        const count = bundles.byId.get(edge.id).length;
        const caption = compactLabel(relationLabel(edge), 29, 2);
        const label = count > 1 ? `${caption} · ${count} bản ghi` : caption;
        return { id: edge.id, hidden:baseIds ? (!baseIds.includes(edge.source) || !baseIds.includes(edge.target)):false, from: edge.source, to: edge.target, label,
          dashes: Boolean(edge.contextOnly),
          title: graphTooltip(count > 1 ? `${label}\nChọn một node để xem bằng chứng của từng bản ghi.` : edgeLabel(edge)),
          arrows: { to: { enabled: edge.type !== "COOPERATES_WITH", scaleFactor: 0.65 } },
          smooth: graphEdgeCurve(edge, group) };
      }));
      const network = viz.network;
      if (previousView) {
        network.moveTo({ position: previousView.position, scale: previousView.scale, animation: false });
        if(nodes.some(node=>!previousView.positions[node.id]))network.fit({animation:false});
      }
      else network.fit({ animation: false });
      applyVisibility(viz);
      if (visibility.current.focusedNodeId) syncFlow();
      network.on("click", () => {
        if (!disposed && visibility.current.focusedNodeId) callbacks.current.onClearSelection?.();
      });
      const chosenId = bundles.byId.get(selection.current)?.[0].id;
      const chosen = chosenId && viz.edges.get(chosenId);
      if (chosen) {
        network.selectEdges([chosen.id]);
        if (!previousView || previousView.selectedEdgeId !== selection.current ||
            !previousView.positions[chosen.from] || !previousView.positions[chosen.to]) {
          network.fit({ nodes: [chosen.from, chosen.to], animation: false });
        }
      }
      if(!chosen && selectedNode.current && viz.nodes.get(selectedNode.current))network.selectNodes([selectedNode.current],false);
      if (previousView && !visibility.current.focusedNodeId) {
        const targets = nodes.filter(node => !previousView.positions[node.id])
          .map(node => ({ id: node.id, y: positions.get(node.id).y }));
        stopExpansion = settleGraphNodes(viz.nodes, targets);
      }
      let dragging = false;
      let pinned = [];
      const freeze = () => {
        if (disposed || dragging) return;
        clearTimeout(settleTimer);
        network.setOptions({ physics: { enabled: false } });
      };
      network.on("dragStart", ({ nodes: dragged }) => {
        if (disposed || !dragged.length) return; // Panning leaves the layout alone.
        clearTimeout(settleTimer);
        dragging = true;
        if (pinned.length) viz.nodes.update(pinned.map(id => ({ id, fixed: false })));
        pinned = [];
        network.setOptions({ physics: { enabled: true } });
      });
      network.on("dragEnd", ({ nodes: dragged }) => {
        if (disposed || !dragged.length) return;
        dragging = false;
        // Keep the released node where the user placed it while neighbors settle.
        pinned = dragged;
        const current = network.getPositions(dragged);
        viz.nodes.update(dragged.map(id => ({ id, ...current[id], fixed: true })));
        settleTimer = setTimeout(freeze, 2000);
      });
      network.on("stabilized", freeze);
    });
    viz.registerOnEvent("clickNode", ({ nodeId }) => { if (!disposed && !visibility.current.focusedNodeId) { const shortcut=navigation.current.find(link=>link.id===nodeId);if(shortcut)callbacks.current.onSourceSelect?.(shortcut.candidate);else callbacks.current.onNodeSelect(nodeId); } });
    viz.registerOnEvent("clickEdge", ({ edgeId }) => { if (!disposed && !visibility.current.focusedNodeId) { const shortcut=navigation.current.find(link=>link.id+':link'===edgeId);if(shortcut)callbacks.current.onSourceSelect?.(shortcut.candidate);else callbacks.current.onEdgeSelect(edgeId); } });
    viz.registerOnEvent("error", () => { if (!disposed) setRenderError("Không vẽ được đồ thị. Hãy tải lại trang."); });
    viz.render();
    const stopResize = watchGraphSize(containerRef.current, () => disposed || visibility.current.focusedNodeId ? null : viz.network);
    return () => {
      stopExpansion();
      stopFlow.current?.();
      if (viz.network && !destroyed) {
        savedView.current = { key: viewKey, selectedEdgeId: selection.current, positions: viz.network.getPositions(),
          position: viz.network.getViewPosition(), scale: viz.network.getScale() };
      }
      disposed = true; stopResize();
      clearTimeout(settleTimer);
      disposeNetwork();
      if (graphRef.current === viz) graphRef.current = null;
    };
  }, [id, nodes, edges, bundles, rootId, viewKey, JSON.stringify(sourceLinks.map(link=>link.id))]);
  useEffect(() => {
    const viz = graphRef.current;
    applyVisibility(viz);
    if (frameVersion !== framedVersion.current && viz?.network) {
      framedVersion.current = frameVersion;
      viz.network.fit({ nodes: visibleNodeIds, animation: false });
    }
  }, [JSON.stringify(visibleNodeIds), focusedNodeId, nodes, edges, frameVersion]);
  useEffect(syncFlow, [focusedNodeId]);
  useEffect(() => {
    const viz = graphRef.current;
    const chosenId = bundles.byId.get(selectedEdgeId)?.[0].id;
    const chosen = chosenId && viz?.edges.get(chosenId);
    if (viz?.network) {
      if(chosen)viz.network.selectEdges([chosen.id]);
      else if(selectedNodeId && viz.nodes.get(selectedNodeId))viz.network.selectNodes([selectedNodeId],false);
      else viz.network.unselectAll();
      if (chosen) viz.network.fit({ nodes: [chosen.from, chosen.to], animation: false });
    }
  }, [selectedEdgeId,selectedNodeId,bundles]);
  function zoom(factor) {
    const network = graphRef.current?.network;
    if (network) network.moveTo({ scale: Math.max(0.15, Math.min(3, network.getScale() * factor)), animation: false });
  }
  return <GraphViewport focusLabel={focusedNode && `Liên hệ trực tiếp · ${focusedNode.label}`}
    overview={fixture ? "Dữ liệu minh họa" : `${visibleNodeIds?.length ?? nodes.length} đối tượng · ${visibleEdgeCount ?? edges.length} bản ghi quan hệ`}
    frameLabel="Căn giữa" onFrame={() => graphRef.current?.network?.fit({ animation: false })}
    onZoom={zoom} onRestore={onClearSelection}>
    <div id={id} ref={containerRef} className="absolute inset-0 h-full w-full" role="img" aria-label={focusedNode ? `Liên hệ trực tiếp của ${focusedNode.label}` : "Sơ đồ doanh nghiệp, nhân sự và sự kiện"} />
    {renderError && <p role="alert" className="absolute inset-x-4 top-14 rounded bg-red-50 p-3 text-sm text-red-700">{renderError}</p>}
  </GraphViewport>;
}
