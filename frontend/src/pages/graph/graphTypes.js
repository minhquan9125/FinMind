// Display metadata for entity types supported by the graph API.
export const nodeTypes = [
  { type: "Company", label: "Doanh nghiệp", color: "#EDF4FF", border: "#A2C1EC", shape: "box" },
  { type: "Person", label: "Nhân sự", color: "#F1F6FC", border: "#AFC4DD", shape: "ellipse" },
  { type: "Event", label: "Sự kiện", color: "#F4EFFF", border: "#B4A3D5", shape: "diamond" },
];

export const graphStyle = {
  background: "#FBFDFF",
  text: "#233C5D",
  edgeText: "#3D5A80",
  connection: "#91A8C6",
  activeConnection: "#2166D8",
  collaboration: "#7895B6",
  control: "#BDCBDE",
  selection: "#2166D8",
  trace: "#2166D8",
  traceHead: "#2166D8",
  font: "Inter, Segoe UI, sans-serif",
  nodeFontSize: 18,
  edgeFontSize: 12,
};

const branchType = { label: "Nhóm quan hệ", color: "#F0F5FC", border: "#C8D7EB", shape: "box" };

export function graphNodeType(type) {
  if (type === "Branch") return branchType;
  return nodeTypes.find(item => item.type === type) ||
    { label: type, color: "#F5F7FB", border: "#A7B9D1", shape: "ellipse" };
}

export function graphNodeAppearance(type, { root = false, selected = false, related = false } = {}) {
  const { shape, color: background, border } = graphNodeType(type);
  const fill = root ? "#2166D8" : selected ? "#EAF2FF" : background;
  const emphasis = { background: fill, border: graphStyle.selection };
  return {
    shape,
    color: { background: fill, border: selected ? emphasis.border : border, highlight: emphasis, hover: emphasis },
    shapeProperties: { borderRadius: 10 },
    font: { size: root ? 24 : type === "Person" ? 17 : graphStyle.nodeFontSize, color: root ? "#FFFFFF" : graphStyle.text },
    borderWidth: selected ? 2.5 : root || related ? 2 : 1.2,
    shadow: { enabled: false },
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
