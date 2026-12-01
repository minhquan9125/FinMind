import { graphNodeType, graphStyle, nodeTypes } from "./graphTypes.js";

export function GraphMarker({ type }) {
  return <span aria-hidden="true" className={`gg-marker gg-marker--${type.shape}`} style={{ backgroundColor: type.color, borderColor: type.border }} />;
}

export default function GraphLegend({ branches = false }) {
  const types = branches ? [...nodeTypes, graphNodeType("Branch")] : nodeTypes;
  return <ul className="gg-legend" aria-label="Chú giải sơ đồ">
    {types.map(type => <li key={type.label}>
      <GraphMarker type={type} />
      {type.label}
    </li>)}
    <li><span aria-hidden="true" style={{ color: graphStyle.connection }}>→</span>Quan hệ có hướng</li>
    <li><span aria-hidden="true" style={{ color: graphStyle.collaboration }}>—</span>Hợp tác hai bên</li>
    <li><span aria-hidden="true" className="gg-legend-dashed" />{branches ? "Đường mở nhóm" : "Đường nối trung gian"}</li>
    <li><span aria-hidden="true" className="gg-marker gg-marker--selected" style={{ borderColor: graphStyle.selection }} />Đang chọn</li>
  </ul>;
}
