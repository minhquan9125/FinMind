import { useEffect, useId, useRef, useState } from "react";
import NeoVis from "neovis.js";
import { defaultGraphPositions } from "./graphModel.js";
import { displayDate, relationLabel, watchGraphSize } from './graphPresentation.js';

const colors = { Company: "#B7F0BE", Person: "#BFDBFE", Event: "#FED7AA" };
function compactLabel(node) {
  const short = node.ticker || node.aliases?.find(a => /^[A-Z0-9.-]{2,12}$/.test(a));
  if (short) return short;
  const words = node.label.split(/\s+/), lines = [];
  let line = "";
  for (const word of words) {
    if (line && line.length + word.length > 17) { lines.push(line); line = ""; }
    if (lines.length === 3) break;
    line += (line ? " " : "") + word;
  }
  if (line && lines.length < 3) lines.push(line);
  const label = lines.join("\n");
  return label.replace(/\n/g, " ").length < node.label.length ? label + "…" : label;
}
function tooltip(text) {
  const element = document.createElement("div");
  element.textContent = text;
  element.style.cssText = "max-width:280px;white-space:pre-wrap;overflow-wrap:anywhere;padding:6px";
  return element;
}
function edgeLabel(edge) {
  const time = edge.temporal || {};
  const period = time.as_of ? displayDate(time.as_of) : (time.valid_from || time.valid_to ? `${time.valid_from ? displayDate(time.valid_from) : "…"} → ${time.valid_to ? displayDate(time.valid_to) : "…"}` : "");
  return `${relationLabel(edge)}${period ? "\n" + period : ""}`;
}
export default function GraphCanvas({ nodes, edges, rootId, visibleNodeIds, selectedEdgeId, selectedNodeId, sourceLinks = [], onSourceSelect, fixture = false, viewKey = rootId, onNodeSelect, onEdgeSelect }) {
  const id = "neo4j-graph-" + useId().replace(/:/g, "");
  const containerRef = useRef(null), graphRef = useRef(null);
  const savedView = useRef(null);
  const visibility=useRef(visibleNodeIds);visibility.current=visibleNodeIds;
  const callbacks = useRef({ onNodeSelect, onEdgeSelect, onSourceSelect });
  const navigation=useRef(sourceLinks);navigation.current=sourceLinks;
  const selection = useRef(selectedEdgeId); selection.current = selectedEdgeId;
  const selectedNode = useRef(selectedNodeId); selectedNode.current=selectedNodeId;
  callbacks.current = { onNodeSelect, onEdgeSelect, onSourceSelect };
  const [renderError, setRenderError] = useState("");
  useEffect(() => {
    let disposed = false;
    let settleTimer, expansionFrame;
    setRenderError("");
    const positions = defaultGraphPositions(nodes, edges, rootId);
    const previousView = savedView.current?.key === viewKey ? savedView.current : null;
    const grouped = new Map();
    edges.forEach(edge => {
      const key = JSON.stringify([edge.source, edge.target].sort());
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(edge.id);
    });
    // dataFunction disables Neovis's Bolt driver. Public datasets receive only
    // the existing API result; original entity/relation IDs stay unchanged.
    const viz = new NeoVis({
      containerId: id, dataFunction: () => [], groupAsLabel: false,
      visConfig: {
        autoResize: true,
        layout: { improvedLayout: false },
        nodes: { shape: "circle", margin: 10, borderWidth: 1.5,
          widthConstraint: { minimum: 82, maximum: 82 }, heightConstraint: { minimum: 82 },
          font: { size: 14, face: "Arial", color: "#172B22", multi: false, strokeWidth: 0 } },
        edges: { width: 1.4, color: { color: "#929CA4", highlight: "#2563EB", hover: "#2563EB", inherit: false },
          arrows: { to: { enabled: true, scaleFactor: 0.65 } },
          font: { size: 12, face: "Arial", color: "#52667D", align: "horizontal", strokeWidth: 4, strokeColor: "#F5F7F8" } },
        interaction: { hover: true, tooltipDelay: 180, dragNodes: true, dragView: true, zoomView: true, multiselect: false },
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
      viz.nodes.add(nodes.map(node => {
        const color = colors[node.type] || "#E2E8F0";
        return { id: node.id, hidden:visibility.current ? !visibility.current.includes(node.id):false, label: compactLabel(node), title: tooltip(node.label),
          color: { background: color, border: node.id === rootId ? "#65B976" : color,
            highlight: { background: color, border: "#2563EB" }, hover: { background: color, border: "#65B976" } },
          borderWidth: node.id === rootId ? 2.5 : 1.5,
          ...(previousView?.positions[node.id] || positions.get(node.id)), fixed: false };
      }));
      const links=navigation.current;
      const left=Math.min(0,...[...positions.values()].map(p=>p.x))-260;
      viz.nodes.add(links.map((link,i)=>({id:link.id,label:link.label,shape:'box',
        title:tooltip('Nút chuyển nguồn dữ liệu, không phải thực thể hoặc quan hệ nghiệp vụ'),
        color:{background:'#eff6ff',border:'#2563eb'},font:{color:'#1e40af',size:16},
        widthConstraint:{minimum:140,maximum:180},heightConstraint:{minimum:50},
        x:left,y:(i-(links.length-1)/2)*160,fixed:true})));
      viz.edges.add(links.map(link=>({id:link.id+':link',from:rootId,to:link.id,dashes:true,
        arrows:{to:{enabled:false}},color:{color:'#93b4dc'},label:'Chuyển nguồn',
        font:{size:11,color:'#5b7390'},smooth:false})));
      viz.edges.add(edges.map(edge => {
        const group = grouped.get(JSON.stringify([edge.source, edge.target].sort()));
        const index = group.indexOf(edge.id);
        return { id: edge.id, hidden:visibility.current ? (!visibility.current.includes(edge.source) || !visibility.current.includes(edge.target)):false, from: edge.source, to: edge.target, label: (()=>{
          const peers=edges.filter(e=>e.source===edge.source && e.target===edge.target && e.type===edge.type && e.attributes?.position===edge.attributes?.position);
          return peers.length>1 ? (peers[0].id===edge.id?`${relationLabel(edge)} · ${peers.length} bản ghi`:'') : edgeLabel(edge);
        })(),
          dashes: Boolean(edge.contextOnly),
          title: tooltip(`${edge.type}\n${edge.id}\n${edgeLabel(edge)}`),
          arrows: { to: { enabled: edge.type !== "COOPERATES_WITH", scaleFactor: 0.65 } },
          smooth: group.length > 1 ? { enabled: true, type: index % 2 ? "curvedCCW" : "curvedCW",
            roundness: 0.16 + Math.floor(index / 2) * 0.14 } : false };
      }));
      const network = viz.network;
      if (previousView) {
        network.moveTo({ position: previousView.position, scale: previousView.scale, animation: false });
        if(nodes.some(node=>!previousView.positions[node.id]))network.fit({animation:false});
      }
      else network.fit({ animation: false });
      const chosen = selection.current && viz.edges.get(selection.current);
      if (chosen) {
        network.selectEdges([chosen.id]);
        if (!previousView || previousView.selectedEdgeId !== chosen.id ||
            !previousView.positions[chosen.from] || !previousView.positions[chosen.to]) {
          network.fit({ nodes: [chosen.from, chosen.to], animation: false });
        }
      }
      if(!chosen && selectedNode.current && viz.nodes.get(selectedNode.current))network.selectNodes([selectedNode.current],false);
      // Reveal newly opened nodes from the center; polling keeps existing positions.
      if(!window.matchMedia('(prefers-reduced-motion: reduce)').matches){
        const fresh=nodes.filter(n=>n.id!==rootId && !previousView?.positions[n.id]);
        const targets=fresh.map(n=>({id:n.id,...positions.get(n.id)}));
        if(targets.length){
          const began=performance.now();
          const animate=now=>{
            if(disposed)return;
            const t=Math.min(1,(now-began)/420), ease=1-Math.pow(1-t,3);
            viz.nodes.update(targets.map(n=>({id:n.id,x:n.x*ease,y:n.y*ease})));
            if(t<1)expansionFrame=requestAnimationFrame(animate);
          };
          expansionFrame=requestAnimationFrame(animate);
        }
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
      containerRef.current?.setAttribute("aria-label", "Sơ đồ doanh nghiệp, nhân sự và sự kiện");
    });
    viz.registerOnEvent("clickNode", ({ nodeId }) => { if (!disposed) { const shortcut=navigation.current.find(link=>link.id===nodeId);if(shortcut)callbacks.current.onSourceSelect?.(shortcut.candidate);else callbacks.current.onNodeSelect(nodeId); } });
    viz.registerOnEvent("clickEdge", ({ edgeId }) => { if (!disposed) { const shortcut=navigation.current.find(link=>link.id+':link'===edgeId);if(shortcut)callbacks.current.onSourceSelect?.(shortcut.candidate);else callbacks.current.onEdgeSelect(edgeId); } });
    viz.registerOnEvent("error", () => { if (!disposed) setRenderError("Không vẽ được đồ thị. Hãy tải lại trang."); });
    viz.render();
    const stopResize = watchGraphSize(containerRef.current, () => disposed ? null : viz.network);
    return () => {
      if (viz.network && !destroyed) {
        savedView.current = { key: viewKey, selectedEdgeId: selection.current, positions: viz.network.getPositions(),
          position: viz.network.getViewPosition(), scale: viz.network.getScale() };
      }
      disposed = true; cancelAnimationFrame(expansionFrame); stopResize();
      clearTimeout(settleTimer);
      disposeNetwork();
      if (graphRef.current === viz) graphRef.current = null;
    };
  }, [id, nodes, edges, rootId, viewKey, JSON.stringify(sourceLinks.map(link=>link.id))]);
  useEffect(() => {
    const viz = graphRef.current;
    const chosen = selectedEdgeId && viz?.edges.get(selectedEdgeId);
    if (viz?.network) {
      if(chosen)viz.network.selectEdges([selectedEdgeId]);
      else if(selectedNodeId && viz.nodes.get(selectedNodeId))viz.network.selectNodes([selectedNodeId],false);
      else viz.network.unselectAll();
      if (chosen) viz.network.fit({ nodes: [chosen.from, chosen.to], animation: false });
    }
  }, [selectedEdgeId,selectedNodeId]);
  useEffect(()=>{
    const viz=graphRef.current;
    if(!viz?.network || !visibleNodeIds)return;
    const shown=new Set(visibleNodeIds);
    viz.nodes.update(nodes.filter(n=>viz.nodes.get(n.id)).map(n=>({id:n.id,hidden:!shown.has(n.id)})));
    viz.edges.update(edges.filter(e=>viz.edges.get(e.id)).map(e=>({id:e.id,hidden:!shown.has(e.source)||!shown.has(e.target)})));
    viz.network.redraw();
  },[JSON.stringify(visibleNodeIds),nodes,edges]);
  function zoom(factor) {
    const network = graphRef.current?.network;
    if (network) network.moveTo({ scale: Math.max(0.15, Math.min(3, network.getScale() * factor)), animation: false });
  }
  return <div style={{height:"clamp(360px, 70vh, 800px)",minWidth:0}} className="relative h-[65vh] min-h-[320px] max-h-[800px] w-full overflow-hidden rounded-xl border border-slate-200 bg-[#F5F7F8]">
    <div id={id} ref={containerRef} className="absolute inset-0 h-full w-full" aria-label="Sơ đồ doanh nghiệp, nhân sự và sự kiện" />
    {renderError && <p role="alert" className="absolute inset-x-4 top-14 rounded bg-red-50 p-3 text-sm text-red-700">{renderError}</p>}
    <div className="absolute bottom-3 right-3 flex gap-1 rounded-lg border border-slate-300 bg-white p-1 shadow-sm">
      <button type="button" aria-label="Phóng to" className="min-h-10 min-w-10 rounded hover:bg-slate-100" onClick={() => zoom(1.2)}>＋</button>
      <button type="button" aria-label="Thu nhỏ" className="min-h-10 min-w-10 rounded hover:bg-slate-100" onClick={() => zoom(1 / 1.2)}>−</button>
      <button type="button" className="min-h-10 rounded px-2 text-xs hover:bg-slate-100" onClick={() => graphRef.current?.network?.fit({ animation: false })}>Căn giữa</button>
    </div>
    <span className="absolute right-3 top-3 rounded border bg-white/95 px-2 py-1 text-[11px] text-slate-600">{fixture ? "Dữ liệu minh họa" : "Liên hệ theo tài liệu"}</span>
  </div>;
}
