import { Focus, Maximize, Minus, Network, Plus, RotateCcw } from "lucide-react";
import Button from "../../shared/ui/Button.jsx";

export default function GraphViewport({ children, focusLabel, overview, frameLabel, onFrame, onZoom, onRestore, restoreLabel = "Hiện lại cả khung" }) {
  const Icon = focusLabel ? Focus : Network;
  return (
    <div className="gg-viewport" data-focused={Boolean(focusLabel)}>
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
        </div>
      </div>
      <div className="gg-canvas relative overflow-hidden">{children}</div>
    </div>
  );
}
