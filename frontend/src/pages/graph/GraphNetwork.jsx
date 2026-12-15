import { Component, Suspense, forwardRef, lazy, useCallback, useImperativeHandle, useRef, useState } from 'react';
import { Box, RotateCcw, RotateCw, ScanLine, Waypoints } from 'lucide-react';
import { MotionConfig, motion } from 'motion/react';
import KnowledgeNetwork from './KnowledgeNetwork.jsx';

const SpatialNetwork = lazy(() => import('./SpatialNetwork.jsx'));
const press = { type: 'spring', stiffness: 550, damping: 30, restSpeed: 10 };

function hasWebGL() {
  try {
    const context = document.createElement('canvas').getContext('webgl2');
    context?.getExtension('WEBGL_lose_context')?.loseContext();
    return Boolean(context);
  } catch {
    return false;
  }
}

class SpatialBoundary extends Component {
  static getDerivedStateFromError() { return { failed: true }; }
  state = { failed: false };
  componentDidCatch() { this.props.onUnavailable(); }
  render() { return this.state.failed ? null : this.props.children; }
}

// Tạm ẩn chế độ 3D; đổi thành true để bật lại.
const SPATIAL_ENABLED = false;

export default forwardRef(function GraphNetwork(props, ref) {
  const network = useRef(null);
  const [supported, setSupported] = useState(hasWebGL);
  const [preferSpatial, setPreferSpatial] = useState(() => sessionStorage.getItem('finmind-graph-mode') !== '2d');
  function chooseMode(next) {
    setPreferSpatial(next);
    sessionStorage.setItem('finmind-graph-mode', next ? '3d' : '2d');
  }
  const spatial = SPATIAL_ENABLED && supported && preferSpatial;
  const disableSpatial = useCallback(() => setSupported(false), []);
  useImperativeHandle(ref, () => ({
    frame: () => network.current?.frame(),
    zoom: factor => network.current?.zoom(factor),
  }), []);

  return <MotionConfig reducedMotion="user">
    {spatial ? <SpatialBoundary onUnavailable={disableSpatial}>
      <Suspense fallback={<p className="gg-space-loading" role="status">Đang mở sơ đồ 3D…</p>}>
        <SpatialNetwork ref={network} {...props} onUnavailable={disableSpatial} />
      </Suspense>
    </SpatialBoundary> : <KnowledgeNetwork ref={network} {...props} />}
    {spatial && <div className="gg-spatial-guide" role="group" aria-label="Góc nhìn 3D">
      <button type="button" aria-label="Xoay trái" title="Xoay trái" onClick={() => network.current?.rotate(-Math.PI / 9)}><RotateCcw size={15} aria-hidden="true" /></button>
      <button type="button" aria-label="Xoay phải" title="Xoay phải" onClick={() => network.current?.rotate(Math.PI / 9)}><RotateCw size={15} aria-hidden="true" /></button>
      <button type="button" onClick={() => network.current?.frame()}><ScanLine size={15} aria-hidden="true" />Chính diện</button>
    </div>}
    {SPATIAL_ENABLED && <div className="gg-network-mode" role="group" aria-label="Chế độ hiển thị sơ đồ">
      <motion.button type="button" whileTap={supported ? { scale: 0.97 } : undefined} transition={press}
        aria-pressed={spatial} disabled={!supported} onClick={() => chooseMode(true)}><Box size={14} aria-hidden="true" />3D</motion.button>
      <motion.button type="button" whileTap={{ scale: 0.97 }} transition={press} aria-pressed={!spatial}
        onClick={() => chooseMode(false)}><Waypoints size={14} aria-hidden="true" />2D</motion.button>

    </div>}
  </MotionConfig>;
});
