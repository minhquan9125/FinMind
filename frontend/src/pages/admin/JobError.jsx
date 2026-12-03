import { jobErrorView } from './jobErrors.js';

export default function JobError({ details }) {
  const error = jobErrorView(details);
  if (!error) return null;
  return <div className="mt-2 max-w-2xl space-y-1 rounded border border-red-200 bg-red-50 p-3 text-sm text-red-800" aria-label="Chi tiết lỗi tác vụ">
    <p><strong>Mã lỗi:</strong> {error.code}</p>
    <p><strong>Bước lỗi:</strong> {error.phase}{error.provider ? ` · Nguồn: ${error.provider}` : ''}{error.httpStatus ? ` · HTTP ${error.httpStatus}` : ''}</p>
    <p className="whitespace-pre-wrap break-words"><strong>Nguyên nhân:</strong> {error.message}</p>
    {error.occurredAt && <p className="text-xs">Ghi nhận: {new Date(error.occurredAt).toLocaleString('vi-VN', {timeZone: 'Asia/Ho_Chi_Minh'})}</p>}
  </div>;
}
