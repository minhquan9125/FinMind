// Dữ liệu minh họa cho băng giá, bản đồ nhiệt và nhịp phiên HOSE.
// Chưa nối nguồn giá thật: khi backend có API giá, chỉ cần thay mảng này.

export const PULSE_SECTORS = { bank: "Ngân hàng", tech: "Công nghệ" };

// tile: "w2" = rộng 2 cột, "h2" = cao 2 hàng (ô to = vốn hóa lớn)
export const pulseCompanies = [
  { code: "VCB", name: "Vietcombank", sector: "bank", price: 49.8, change: 1.22, tile: "w2 h2", note: "Ngân hàng vốn hóa lớn nhất sàn, tăng theo nhóm quốc doanh" },
  { code: "FPT", name: "FPT Corporation", sector: "tech", price: 46.8, change: 2.63, tile: "w2 h2", note: "Dẫn dắt nhóm công nghệ với thanh khoản hơn 17,6 triệu cp" },
  { code: "BID", name: "BIDV", sector: "bank", price: 29.9, change: 1.01, tile: "w2", note: "Tăng nhẹ theo nhóm ngân hàng quốc doanh" },
  { code: "CTG", name: "VietinBank", sector: "bank", price: 30.1, change: 0.17, tile: "", note: "Giữ sắc xanh nhẹ quanh vùng tham chiếu" },
  { code: "TCB", name: "Techcombank", sector: "bank", price: 21.4, change: 1.9, tile: "", note: "Hồi phục tích cực với hơn 14,4 triệu cp khớp lệnh" },
  { code: "MBB", name: "MB", sector: "bank", price: 18.5, change: 0.82, tile: "w2", note: "Thanh khoản duy trì ổn định trên 8,6 triệu cp" },
  { code: "CMG", name: "CMC Corporation", sector: "tech", price: 19.4, change: 6.89, tile: "", note: "Bứt phá mạnh nhất nhóm công nghệ trong phiên" },
  { code: "ELC", name: "ELCOM", sector: "tech", price: 11.0, change: 3.77, tile: "", note: "Đà tăng tích cực cùng thanh khoản cải thiện" },
  { code: "ITD", name: "ITD", sector: "tech", price: 10.4, change: -0.95, tile: "w2", note: "Điều chỉnh nhẹ với thanh khoản thấp" },
  { code: "ICT", name: "ICT", sector: "tech", price: 15.45, change: -0.32, tile: "w2", note: "Biến động hẹp quanh tham chiếu" },
];

export const pulseIndices = [
  { code: "VN-INDEX", price: 1659.55, change: 0.59 },
  { code: "VN30", price: 1766.97, change: 0.78 },
  { code: "HNX-INDEX", price: 225.67, change: 0.37 },
];

export const pulseBreadth = { up: 214, flat: 58, down: 121 };
