import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from 'react';
import cytoscape from 'cytoscape';
import fcose from 'cytoscape-fcose';
import { edgeKey, graphElements, graphStyles, nodeKey } from './cytoscapeModel.js';
import { installGraphRepulsion, placeGraphLabel } from './graphRepulsion.js';
import { spatialLayout } from './spatialGraph.js';

cytoscape.use(fcose);

// Cytoscape owns layout, hit testing, node dragging, zoom and parallel edges.
// It receives API data only; database connections and evidence stay outside this component.
export default forwardRef(function KnowledgeNetwork({ nodes, edges, rootId, visibleNodeIds,
  visibleEdgeIds, selectedNodeId, selectedEdgeId, viewKey, onNodeSelect, onEdgeSelect, onClearSelection }, ref) {
  const host = useRef(null), instance = useRef(null), layout = useRef(null), fitFrame = useRef(null);
  const repulsion = useRef(null), tooltipElement = useRef(null);
  const callbacks = useRef({}); callbacks.current = { onNodeSelect, onEdgeSelect, onClearSelection };
  const [error, setError] = useState(''), [tooltip, setTooltip] = useState(null);
  const [tooltipPosition, setTooltipPosition] = useState({x:10,y:10});
  const elements = useMemo(() => graphElements(nodes, edges, rootId), [nodes, edges, rootId]);
  const elementKey = elements.map(element => element.data.id).sort().join('\n');
  const previousKey = useRef(null);
  function frame() {
    const cy = instance.current;
    if (!cy || cy.destroyed()) return;
    const shown = cy.elements(':visible');
    if (shown.length) {
      cy.fit(shown, host.current.clientWidth < 600 ? 24 : 36);
      // Keep tiny graphs at a readable natural size.
      if (cy.zoom() > 1.2) cy.zoom({level:1.2, renderedPosition:{x:cy.width()/2,y:cy.height()/2}});
    }
  }
  useImperativeHandle(ref, () => ({
    frame,
    zoom(factor) {
      const cy = instance.current;
      if (cy) cy.zoom({level:Math.max(.15, Math.min(2.5, cy.zoom()*factor)), renderedPosition:{x:cy.width()/2,y:cy.height()/2}});
    },
  }));
  useEffect(() => {
    let cy;
    try {
      cy = cytoscape({container:host.current, elements:[], style:graphStyles,
        layout:{name:'preset'}, minZoom:.15, maxZoom:2.5, pixelRatio:Math.min(window.devicePixelRatio || 1, 2),
        boxSelectionEnabled:false, autounselectify:true});
      instance.current = cy;
      repulsion.current = installGraphRepulsion(cy);
      cy.on('tap', 'node', event => callbacks.current.onNodeSelect?.(event.target.data('originalId')));
      cy.on('tap', 'edge', event => callbacks.current.onEdgeSelect?.(event.target.data('originalId')));
      cy.on('tap', event => {if (event.target === cy) callbacks.current.onClearSelection?.();});
      cy.on('mouseover', 'node, edge', event => {
        event.target.addClass('hovered');
        const target=event.target, relation=target.isEdge();
        setTooltip({text:target.data(relation ? 'caption' : 'fullLabel'), relation,
          source:relation ? target.source().data('fullLabel') : '', target:relation ? target.target().data('fullLabel') : '',
          anchor:event.renderedPosition,
          obstacles:cy.nodes().filter(node=>node.visible()).map(node=>node.renderedBoundingBox({includeLabels:true,includeOverlays:false})),
        });
        host.current.style.cursor = 'pointer';
      });
      cy.on('mouseout', 'node, edge', event => {event.target.removeClass('hovered');setTooltip(null);host.current.style.cursor = '';});
      cy.on('pan zoom grab', () => setTooltip(null));
    } catch {
      setError('Không thể hiển thị sơ đồ. Mở Danh sách để đọc quan hệ và bằng chứng.');
    }
    const observer = new ResizeObserver(() => {
      if (!cy || cy.destroyed()) return;
      cy.resize();
      cancelAnimationFrame(fitFrame.current);
      fitFrame.current = requestAnimationFrame(frame);
    });
    observer.observe(host.current);
    return () => {observer.disconnect();cancelAnimationFrame(fitFrame.current);repulsion.current?.destroy();repulsion.current=null;layout.current?.stop();cy?.destroy();instance.current=null;previousKey.current=null;};
  }, []);
  useLayoutEffect(() => {
    if (!tooltip || !tooltipElement.current || !host.current) return;
    const box=tooltipElement.current.getBoundingClientRect();
    setTooltipPosition(placeGraphLabel(tooltip.anchor,{width:box.width,height:box.height},
      {width:host.current.clientWidth,height:host.current.clientHeight},tooltip.obstacles));
  }, [tooltip]);
  useEffect(() => {
    const cy = instance.current;
    if (!cy) return;
    const ids = new Set(elements.map(element => element.data.id));
    cy.batch(() => {
      cy.elements().filter(element => !ids.has(element.id())).remove();
      for (const element of elements) {
        const existing = cy.getElementById(element.data.id);
        if (existing.length) existing.data(element.data);
        else cy.add(element);
      }
    });
    const nextKey = `${viewKey}:${elementKey}`;
    if (previousKey.current !== nextKey) {
      previousKey.current = nextKey;
      repulsion.current?.cancel();
      layout.current?.stop();
      const directIds = new Set(edges.flatMap(edge =>
        edge.source === rootId ? [edge.target] : edge.target === rootId ? [edge.source] : []));
      const useLanes = nodes.length > 11 && directIds.size === nodes.length - 1;
      const positions = useLanes ? spatialLayout(nodes, edges, rootId) : null;
      // Use the library's force layout for paths that extend beyond the root's neighborhood.
      layout.current = cy.layout(positions ? {
        name:'preset', fit:false,
        positions:node => {
          const [x,y] = positions.get(node.data('originalId'));
          return {x:x*54,y:y*54};
        },
      } : {name:'fcose', quality:'proof', randomize:true, fit:false, animate:false,
        padding:48, nodeDimensionsIncludeLabels:true, nodeSeparation:75,
        idealEdgeLength:140, nodeRepulsion:6000, numIter:1600,
        packComponents:false, fixedNodeConstraint:cy.getElementById(nodeKey(rootId)).length ? [{nodeId:nodeKey(rootId),position:{x:0,y:0}}] : undefined,
      });
      layout.current.run();
      repulsion.current?.settle();
      frame();
    }
  }, [elements, elementKey, rootId, viewKey]);
  useEffect(() => {
    const cy = instance.current;
    if (!cy) return;
    repulsion.current?.cancel();
    const nodeIds = visibleNodeIds ? new Set(visibleNodeIds) : null;
    const edgeIds = visibleEdgeIds ? new Set(visibleEdgeIds) : null;
    cy.batch(() => {
      cy.nodes().forEach(node => node.style('display', !nodeIds || nodeIds.has(node.data('originalId')) ? 'element' : 'none'));
      cy.edges().forEach(edge => {
        const endpointsShown = !nodeIds || (nodeIds.has(edge.source().data('originalId')) && nodeIds.has(edge.target().data('originalId')));
        edge.style('display', (!edgeIds || edgeIds.has(edge.data('originalId'))) && endpointsShown ? 'element' : 'none');
      });
      cy.elements().removeClass('active muted');
      if (selectedNodeId) {
        const selected = cy.getElementById(nodeKey(selectedNodeId));
        if (selected.length) {
          const neighbors = selected.closedNeighborhood();
          cy.elements().difference(neighbors).addClass('muted');
          selected.addClass('active');selected.connectedEdges().addClass('active');
        }
      }
      if (selectedEdgeId) cy.getElementById(edgeKey(selectedEdgeId)).addClass('active');
    });
    // Restoring a hidden branch also restores its collision bounds.
    repulsion.current?.settle();
  }, [elements, visibleNodeIds, visibleEdgeIds, selectedNodeId, selectedEdgeId]);
  return <>
    <div ref={host} className="absolute inset-0 h-full w-full gg-network" role="img" aria-label="Mạng lưới quan hệ doanh nghiệp, nhân sự và sự kiện. Có thể chọn đối tượng từ danh sách bên dưới." data-renderer="cytoscape" />
    {tooltip && <div ref={tooltipElement} className={`gg-network-tooltip${tooltip.relation ? ' gg-relation-tooltip' : ''}`} role="tooltip" style={{left:tooltipPosition.x,top:tooltipPosition.y}}>
      {tooltip.relation && <span className="gg-relation-endpoints">{tooltip.source} → {tooltip.target}</span>}
      <span className="gg-relation-description">{tooltip.text}</span>
      {tooltip.relation && <small>Bấm đường nối để xem bằng chứng</small>}
    </div>}
    {error && <p role="alert" className="gg-render-error">{error}</p>}
  </>;
});
