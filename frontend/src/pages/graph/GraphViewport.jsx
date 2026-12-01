import { Focus, Maximize, Maximize2, Minimize2, Minus, Network, Plus, RotateCcw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import Button from "../../shared/ui/Button.jsx";
import useDialogFocus from "../../shared/ui/useDialogFocus.js";

export default function GraphViewport({ children, focusLabel, overview, frameLabel, onFrame, onZoom, onRestore, restoreLabel = "Hiện lại cả khung" }) {
  const Icon = focusLabel ? Focus : Network;
  const container = useRef(null);
  const initialFocus = useRef(null);
  const [fullscreen, setFullscreen] = useState(false);
  useDialogFocus(fullscreen, container, initialFocus, () => setFullscreen(false));
  useEffect(() => {
    if (!fullscreen) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {document.body.style.overflow = previous;};
  }, [fullscreen]);
  function toggleFullscreen() {
    setFullscreen(value => !value);
  }
  return (
    <div ref={container} className="gg-viewport" data-focused={Boolean(focusLabel)} data-expanded={fullscreen}
      role={fullscreen ? 'dialog' : undefined} aria-modal={fullscreen ? true : undefined}
      aria-label={fullscreen ? 'Đồ thị tri thức toàn màn hình' : undefined} tabIndex={fullscreen ? -1 : undefined}>
      <div className="gg-canvas-toolbar">
        <div className="gg-canvas-status" role="status" key={focusLabel || "overview"}>
          <Icon size={17} aria-hidden="true" />
          <span title={focusLabel || overview}>{focusLabel || overview}</span>
        </div>
        <div className="gg-canvas-controls" role="group" aria-label="Điều khiển sơ đồ">
          <Button variant="ghost" onClick={() => onZoom(1.2)} aria-label="Phóng to" title="Phóng to"><Plus size={16} aria-hidden="true" /></Button>
          <Button variant="ghost" onClick={() => onZoom(1 / 1.2)} aria-label="Thu nhỏ" title="Thu nhỏ"><Minus size={16} aria-hidden="true" /></Button>
          {focusLabel
            ? <Button variant="secondary" onClick={onRestore}><RotateCcw size={15} aria-hidden="true" />{restoreLabel}</Button>
            : <Button variant="secondary" onClick={onFrame}><Maximize size={15} aria-hidden="true" />{frameLabel}</Button>}
          <Button variant="ghost" onClick={toggleFullscreen} aria-expanded={fullscreen} aria-label={fullscreen ? 'Thoát toàn màn hình' : 'Xem toàn màn hình'} title={fullscreen ? 'Thoát toàn màn hình' : 'Xem toàn màn hình'}>{fullscreen ? <Minimize2 size={16} aria-hidden="true" /> : <Maximize2 size={16} aria-hidden="true" />}</Button>
        </div>
      </div>
      <div className="gg-canvas relative overflow-hidden">{children}</div>
    </div>
  );
}
