// Display metadata for entity types supported by the graph API.
export const nodeTypes = [
  { type: "Company", label: "Doanh nghiệp", color: "#10354A", border: "#5EDCFF", shape: "box" },
  { type: "Person", label: "Nhân sự", color: "#142C49", border: "#84BEFF", shape: "ellipse" },
  { type: "Event", label: "Sự kiện", color: "#2B2348", border: "#C3B1FF", shape: "diamond" },
];

export const graphStyle = {
  background: "#0B192B",
  text: "#EAF7FF",
  edgeText: "#FFE2BE",
  connection: "#E59C54",
  activeConnection: "#FFC27C",
  collaboration: "#A8C9E9",
  control: "#6C92AE",
  selection: "#8AE9FF",
  trace: "#FFB254",
  traceHead: "#FFF3DC",
  font: "Inter, Segoe UI, sans-serif",
  nodeFontSize: 18,
  edgeFontSize: 12,
};

const branchType = { label: "Nhóm quan hệ", color: "#122A42", border: "#6996B6", shape: "box" };

export function graphNodeType(type) {
  if (type === "Branch") return branchType;
  return nodeTypes.find(item => item.type === type) ||
    { label: type, color: "#142C49", border: "#A6BCD4", shape: "ellipse" };
}

export function graphNodeAppearance(type, { root = false, selected = false, related = false } = {}) {
  const { shape, color: background, border } = graphNodeType(type);
  const fill = root ? "#155475" : selected ? "#174561" : background;
  const emphasis = { background: fill, border: graphStyle.selection };
  return {
    shape,
    color: { background: fill, border: selected ? emphasis.border : border, highlight: emphasis, hover: emphasis },
    shapeProperties: { borderRadius: 9 },
    font: { size: root ? 23 : type === "Person" ? 17 : graphStyle.nodeFontSize, color: graphStyle.text },
    borderWidth: selected ? 3.5 : root || related ? 2.6 : 1.8,
    shadow: { enabled: type !== "Branch" || selected, color: root || selected ? "#42D8FF9C" : border + "44",
      size: selected ? 19 : root ? 15 : 7, x: 0, y: 0 },
  };
}

export function graphEdgeAppearance({ focused = false, control = false, collaboration = false } = {}) {
  const color = control ? graphStyle.control : collaboration ? graphStyle.collaboration :
    focused ? graphStyle.activeConnection : graphStyle.connection;
  return {
    width: focused ? 2.8 : control ? 1.1 : 1.8,
    color: {
      color,
      highlight: graphStyle.activeConnection,
      hover: control ? graphStyle.selection : graphStyle.activeConnection,
      inherit: false,
    },
  };
}
