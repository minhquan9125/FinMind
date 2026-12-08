import { Canvas, useThree } from '@react-three/fiber';
import { Html, Line, OrbitControls } from '@react-three/drei';
import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef } from 'react';
import { QuadraticBezierCurve3, Quaternion, Vector3 } from 'three';
import { motion, useReducedMotion } from 'motion/react';
import { relationshipLabels, spatialLayout, spatialRelationLabel } from './spatialGraph.js';
import { isEventRelation, isPersonnelRelation, relationTag, showsEntitySubtitle } from './graphPresentation.js';
import { graphImages } from './graphImages.js';

const origin = [0, 0, 0];
const defaultView = [0, 0, 1];
const up = new Vector3(0, 1, 0);
const colors = { Company: '#357add', Person: '#19a6a8', Event: '#a084ef' };
const motionFade = { duration: 0.2, ease: [0.22, 1, 0.36, 1] };

function Entity({ node, position, root, active, image, duties, onSelect, onRelationSelect, muted }) {
  const label = node.label || node.ticker || node.id;
  function choose(event) {
    event.stopPropagation();
    onSelect?.(node.id);
  }
  const length = Math.hypot(position[0], position[1]) || 1;
  const cardPosition = root ? [0, -0.9, 0.55] : [position[0] / length * 0.85, position[1] / length * 0.6, 0.45];
  return <group position={position}>
    <mesh onClick={choose} rotation={node.type === 'Company' ? [0.2, 0.34, 0.08] : [0, 0, 0]}>
      {node.type === 'Company' ? <boxGeometry args={root ? [1.25, 1.25, 1.25] : [0.78, 0.78, 0.78]} />
        : node.type === 'Event' ? <octahedronGeometry args={[0.64]} /> : <sphereGeometry args={[0.48, 22, 14]} />}
      <meshStandardMaterial color={colors[node.type] || colors.Company} roughness={0.33} metalness={0.14}
        emissive={colors[node.type] || colors.Company} emissiveIntensity={active ? 0.55 : 0.08}
        transparent={muted} opacity={muted ? 0.5 : 1} />
    </mesh>
    {active && <mesh>
      <sphereGeometry args={[root ? 1.1 : 0.76, 18, 12]} />
      <meshBasicMaterial color="#75bdff" wireframe transparent opacity={0.42} depthWrite={false} />
    </mesh>}
    <Html position={cardPosition} center zIndexRange={[38, 12]} style={{ pointerEvents: 'none' }}>
      <div className="gg-space-card" data-root={root} data-active={active} data-muted={muted}>
        <button type="button" className="gg-space-entity" aria-pressed={active} onClick={choose} title={label}>
          {image && <img src={image} alt="" className="gg-space-photo" data-kind={node.type} />}
          <span>{label}</span>
        </button>
        {duties.map(edge => {
          const role = relationTag(edge);
          return <button key={edge.id} type="button" className="gg-space-duty"
            aria-label={label + ' · ' + role + ' · Xem bằng chứng'} title={role}
            onClick={event => { event.stopPropagation(); onRelationSelect?.(edge.id); }}>{role}</button>;
        })}
      </div>
    </Html>
  </group>;
}

function Link({ edge, from, to, bend, rootId, showLabel, active, onSelect }) {
  const path = useMemo(() => {
    const start = new Vector3(...from);
    const end = new Vector3(...to);
    const mid = start.clone().lerp(end, 0.5);
    const offset = new Vector3(-(end.y-start.y),end.x-start.x,0).normalize();
    mid.addScaledVector(offset,bend);
    const curve = new QuadraticBezierCurve3(start, mid, end);
    const direction = curve.getTangent(0.86).normalize();
    return {
      points: curve.getPoints(12),
      arrow: end.clone().addScaledVector(direction, edge.target === rootId ? -1.02 : -0.62),
      rotation: new Quaternion().setFromUnitVectors(up, direction),
      label: curve.getPoint(edge.source === rootId ? 0.68 : edge.target === rootId ? 0.32 : 0.5),
    };
  }, [from, to, bend, edge.source, edge.target, rootId]);
  const context = edge.ui || edge.contextOnly;
  const partner = edge.type === 'COOPERATES_WITH';
  const color = active ? '#175cb5' : context ? '#8298b1' : isEventRelation(edge) ? '#8d66ac' : partner || isPersonnelRelation(edge) ? '#548e90' : '#7299c4';
  const label = spatialRelationLabel(edge);
  function choose(event) {
    event.stopPropagation();
    onSelect?.(edge.id);
  }
  return <>
    <Line points={path.points} color={color} lineWidth={active ? 2.4 : partner ? 1.9 : 1.4}
      dashed={Boolean(context)} dashSize={0.18} gapSize={0.13} transparent opacity={active ? 1 : 0.74}
      onClick={choose} />
    {!context && !partner && <mesh position={path.arrow} quaternion={path.rotation} onClick={choose}>
      <coneGeometry args={[0.105, 0.27, 9]} />
      <meshBasicMaterial color={color} />
    </mesh>}
    {showLabel && <Html center position={path.label} zIndexRange={[50, 28]} style={{ pointerEvents: 'none' }}>
      <button type="button" className="gg-space-relation" data-active={active} onClick={choose}
        aria-label={label + ' · Xem bằng chứng'} title={label}>{label}</button>
    </Html>}
  </>;
}

function ViewControls({ positions, controlsApi, viewKey, reducedMotion }) {
  const control = useRef();
  const { size, camera, invalidate } = useThree();
  function frame() {
    const values = [...positions.values()];
    const aspect = Math.max(0.25, size.width / size.height);
    const halfWidth = Math.max(3.2, ...values.map(([x]) => Math.abs(x))) + 1.6;
    const halfHeight = Math.max(3, ...values.map(([,y]) => Math.abs(y))) + 2.2;
    const distance = Math.max(halfWidth / aspect, halfHeight) / Math.tan(24 * Math.PI / 180) + 1;
    camera.position.copy(new Vector3(...defaultView).setLength(distance));
    control.current?.target.set(...origin);
    control.current?.update();
    invalidate();
  }
  useLayoutEffect(() => {
    controlsApi.current = {
      frame,
      rotate(angle) {
        const controls = control.current;
        if (!controls) return;
        const offset = camera.position.clone().sub(controls.target).applyAxisAngle(up, angle);
        camera.position.copy(controls.target).add(offset);
        controls.update();
        invalidate();
      },
      zoom(factor) {
        const target = control.current?.target;
        if (!target) return;
        const offset = camera.position.clone().sub(target);
        offset.setLength(Math.max(5, Math.min(180, offset.length() / factor)));
        camera.position.copy(target).add(offset);
        control.current.update();
        invalidate();
      },
    };
    return () => { controlsApi.current = null; };
  });
  useLayoutEffect(() => { frame(); }, [positions, size.width, size.height, viewKey]);
  return <OrbitControls ref={control} makeDefault enableDamping={!reducedMotion} dampingFactor={0.13}
    enablePan={false} enableZoom={size.width > 600} minDistance={5} maxDistance={180} rotateSpeed={0.58}
    minPolarAngle={Math.PI * 0.10} maxPolarAngle={Math.PI * 0.90} />;
}

export default forwardRef(function SpatialNetwork({
  nodes, edges, rootId, visibleNodeIds, visibleEdgeIds, selectedNodeId, selectedEdgeId, viewKey,
  onNodeSelect, onEdgeSelect, onClearSelection, onUnavailable,
}, ref) {
  const controlsApi = useRef(null);
  const canvasElement = useRef(null);
  const reducedMotion = useReducedMotion();
  const visibleNodes = useMemo(() => {
    const ids = visibleNodeIds && new Set(visibleNodeIds);
    return ids ? nodes.filter(node => ids.has(node.id)) : nodes;
  }, [nodes, visibleNodeIds]);
  const visibleEdges = useMemo(() => {
    const ids = visibleEdgeIds && new Set(visibleEdgeIds);
    const nodeIds = new Set(visibleNodes.map(node => node.id));
    return edges.filter(edge => edge.source !== edge.target && nodeIds.has(edge.source) &&
      nodeIds.has(edge.target) && (!ids || ids.has(edge.id)));
  }, [edges, visibleNodes, visibleEdgeIds]);
  const positions = useMemo(() => spatialLayout(nodes, edges, rootId), [nodes, edges, rootId]);
  const visibleById = new Map(visibleNodes.map(node => [node.id,node]));
  const images = useMemo(() => graphImages(nodes, edges), [nodes, edges]);
  const duties = new Map();
  const inlineIds = new Set();
  for (const edge of visibleEdges) {
    if (edge.ui || edge.contextOnly) continue;
    const person = isPersonnelRelation(edge) ? [edge.source, edge.target].find(id => visibleById.get(id)?.type === 'Person' && id !== rootId) : null;
    const endpoint = person || (edge.source === rootId ? edge.target : edge.target === rootId ? edge.source : null);
    if (!endpoint || !showsEntitySubtitle(visibleById.get(endpoint),edge)) continue;
    const existing = duties.get(endpoint) || [];
    if (existing.length && endpoint !== selectedNodeId) continue;
    duties.set(endpoint, [...existing, edge]);
    inlineIds.add(edge.id);
  }
  const displayEdges = visibleEdges.filter(edge => !inlineIds.has(edge.id));
  const labels = relationshipLabels(displayEdges, rootId, selectedNodeId, selectedEdgeId);
  const parallels = useMemo(() => {
    const groups = new Map();
    for (const edge of visibleEdges) {
      const key = JSON.stringify([edge.source, edge.target].sort());
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(edge);
    }
    return new Map([...groups.values()].flatMap(group => group.map((edge, index) => [
      edge.id, (index - (group.length - 1) / 2) * (edge.source < edge.target ? 0.9 : -0.9),
    ])));
  }, [visibleEdges]);
  useImperativeHandle(ref, () => ({
    frame: () => controlsApi.current?.frame(),
    zoom: factor => controlsApi.current?.zoom(factor),
    rotate: angle => controlsApi.current?.rotate(angle),
  }), []);
  useEffect(() => () => canvasElement.current?.removeEventListener('webglcontextlost', onUnavailable), [onUnavailable]);

  return <motion.div className="gg-space" aria-label="Sơ đồ quan hệ 3D" role="group" data-renderer="three"
    initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={motionFade}>
    <Canvas camera={{ fov: 48, position: [0, 0, 20], far: 240 }} dpr={[1, 1.6]} frameloop="demand"
      gl={{ alpha: true, antialias: true, powerPreference: 'high-performance' }}
      onPointerMissed={onClearSelection}
      onCreated={({ gl }) => {
        canvasElement.current = gl.domElement;
        gl.domElement.addEventListener('webglcontextlost', onUnavailable, { once: true });
      }}>
      <hemisphereLight args={['#f4faff', '#173964', 1.55]} />
      <directionalLight position={[-4, 7, 7]} intensity={3.1} />
      <directionalLight color="#77a9ff" position={[4, -4, -4]} intensity={1.5} />
      <ViewControls positions={positions} controlsApi={controlsApi} viewKey={viewKey} reducedMotion={reducedMotion} />
      {visibleEdges.map(edge => <Link key={edge.id} edge={edge} from={positions.get(edge.source)}
        to={positions.get(edge.target)} bend={parallels.get(edge.id)} rootId={rootId}
        showLabel={labels.has(edge.id)} active={edge.id === selectedEdgeId ||
          edge.source === selectedNodeId || edge.target === selectedNodeId} onSelect={onEdgeSelect} />)}
      {visibleNodes.map(node => <Entity key={node.id} node={node} position={positions.get(node.id)}
        root={node.id === rootId} active={node.id === selectedNodeId} onSelect={onNodeSelect}
        image={images.get(node.id)} duties={duties.get(node.id) || []} onRelationSelect={onEdgeSelect}
        muted={Boolean(selectedNodeId && node.id !== selectedNodeId && !visibleEdges.some(edge =>
          (edge.source === selectedNodeId && edge.target === node.id) || (edge.target === selectedNodeId && edge.source === node.id)))} />)}
    </Canvas>
  </motion.div>;
});
