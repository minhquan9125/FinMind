import { ChevronDown } from 'lucide-react';

export function GraphMarker({ type }) {
  return <span aria-hidden="true" className={'gg-marker gg-marker--' + type.shape}
    style={{ backgroundColor: type.color, borderColor: type.border }} />;
}

const entries = [
  ['company', 'Doanh nghiệp', 'Công ty niêm yết hoặc tổ chức xuất hiện trong nguồn.'],
  ['person', 'Nhân sự', 'Cá nhân được nhắc đến trong tài liệu.'],
  ['event', 'Sự kiện', 'Sự kiện có cá nhân hoặc doanh nghiệp liên quan.'],
  ['directed', 'Quan hệ có hướng', 'Đọc từ đầu đường nối về phía mũi tên. Ví dụ Công ty A sở hữu cổ phần của B.'],
  ['partner', 'Hợp tác hai bên', 'Đường liền không có mũi tên, biểu thị hai bên hợp tác.'],
  ['context', 'Đường nối trung gian', 'Nét đứt giữ ngữ cảnh hoặc dẫn sang một nguồn khác.'],
  ['selected', 'Đang chọn', 'Viền sáng đánh dấu đối tượng đang xem chi tiết.'],
];

export default function GraphLegend() {
  return <details className="gg-legend-panel" open>
    <summary><span>Chú thích sơ đồ</span><ChevronDown size={15} aria-hidden="true" /></summary>
    <dl className="gg-legend-grid">
      {entries.map(([kind, label, description]) => <div key={kind}>
        <dt><i className={'gg-key gg-key--' + kind} aria-hidden="true" />{label}</dt>
        <dd>{description}</dd>
      </div>)}
    </dl>
  </details>;
}
