import { isPersonnelRelation } from './graphPresentation.js';
import { companyPortraits } from './graphPortraits.js';

const companies = [
  ['fpt', ['FPT', 'Công ty Cổ phần FPT', 'FPT Corporation', 'Công ty TNHH Đầu tư FPT', 'CTCP Công nghệ HOMA']],
  ['fpt-retail', ['FRT', 'FPT Retail', 'Công ty Cổ phần Bán lẻ Kỹ thuật số FPT']],
  ['fpt-online', ['FOC', 'FPT Online', 'Công ty Cổ phần Dịch vụ Trực tuyến FPT']],
  ['synnex-fpt', ['Synnex FPT', 'Công ty Cổ phần Synnex FPT', 'CTCP SYNNEX FPT']],
  ['fpt-capital', ['FPT Capital', 'Công ty Cổ phần Quản lý quỹ đầu tư FPT']],
  ['fpt-telecom', ['FOX', 'FPT Telecom', 'Công ty Cổ phần Viễn thông FPT']],
  ['fpt-software', ['FPT Software', 'Công ty TNHH Phần mềm FPT']],
  ['fpt-is', ['FPT IS', 'FPT Information System', 'Công ty TNHH FPT IS', 'Công ty TNHH Hệ thống Thông tin FPT']],
  ['fpt-education', ['FPT Education', 'Công ty TNHH Giáo dục FPT', 'Tổ chức Giáo dục FPT']],
  ['fpt-digital', ['FPT Digital', 'Công ty TNHH FPT Digital']],
  ['fpt-smart-cloud', ['FPT Smart Cloud', 'Công ty TNHH FPT Smart Cloud']],
  ['fpt-securities', ['FTS', 'FPT Securities', 'Công ty Cổ phần Chứng khoán FPT']],
  ['mbbank', [
    'MBB', 'MB Bank', 'Ngân hàng TMCP Quân đội', 'Ngân hàng Thương mại Cổ phần Quân đội',
    'Công ty TNHH Quản lý nợ và khai thác tài sản Ngân hàng TMCP Quân đội',
    'CTCP Long Thuận Lộc',
  ]],
  ['mbs', ['MBS', 'Công ty cổ phần Chứng khoán MB']],
  ['mic', ['MIG', 'MIC', 'Tổng Công ty cổ phần Bảo hiểm Quân đội', 'CTCP Đầu tư MIC (MIC Invest)']],
  ['mcredit', ['MCredit', 'Công ty Tài chính TNHH MB Shinsei']],
  ['mb-ageas', ['MB Ageas', 'Công ty TNHH Bảo hiểm Nhân thọ MB AGEAS']],
  ['mb-capital', ['MB Capital', 'Công ty Cổ phần Quản lý quỹ đầu tư MB']],
  ['bidv', [
    'BID', 'BIDV', 'Ngân hàng TMCP Đầu tư và Phát triển Việt Nam', 'Ngân hàng Thương mại Cổ phần Đầu tư và Phát triển Việt Nam',
    'Công ty Liên doanh Tháp BIDV', 'Công ty TNHH MTV Cho thuê Tài chính BIDV (BLC)',
    'Công ty TNHH MTV Quản lý nợ và Khai thác tài sản BIDV (BAMC)', 'CTCP Chứng khoán MHB',
    'Công ty Bảo hiểm Campuchia - Việt Nam (CVI)', 'Công ty Chứng khoán Campuchia - Việt Nam (CVS)',
    'Công ty TNHH Đầu tư phát triển quốc tế', 'Công ty TNHH Lương thực Campuchia - Việt Nam (Cavifoods)',
  ]],
  ['bsc', ['BSI', 'BSC', 'Công ty Cổ phần Chứng khoán Ngân hàng Đầu tư và Phát triển Việt Nam']],
  ['bic', ['BIC', 'Tổng Công ty Cổ phần Bảo hiểm Ngân hàng Đầu tư và phát triển Việt Nam']],
  ['bidv-metlife', ['BIDV MetLife', 'Công ty TNHH Bảo hiểm nhân thọ BIDV Metlife']],
  ['bidc', ['BIDC', 'Ngân hàng Đầu tư và Phát triển Campuchia (BIDC)']],
  ['laovietbank', ['LVB', 'LaoVietBank', 'Ngân hàng Liên doanh Lào-Việt (LVB)']],
  ['vrbank', ['VRB', 'Ngân hàng Liên doanh Việt – Nga', 'Ngân hàng Liên doanh Việt - Nga']],
  ['vietinbank', [
    'CTG', 'VietinBank', 'Ngân hàng TMCP Công Thương Việt Nam', 'Ngân hàng Thương mại Cổ phần Công Thương Việt Nam',
    'Ngân hàng TNHH Công thương Việt Nam tại Lào',
    'Công ty Cho thuê tài chính TNHH MTV Ngân hàng TMCP Công thương Việt Nam',
    'Công ty TNHH MTV Cho thuê tài chính Ngân hàng TMCP Công thương Việt Nam',
    'Công ty TNHH MTV Chuyển tiền Toàn cầu - Ngân hàng TMCP Công thương Việt Nam',
    'Công ty TNHH MTV Chuyển tiền Toàn Cầu - VietinBank',
    'Công ty TNHH MTV Quản lý Quỹ Ngân hàng TMCP Công thương Việt Nam',
    'Công ty TNHH MTV Quản lý nợ và Khai thác Tài sản Ngân hàng TMCP Công thương Việt Nam',
    'Công ty TNHH MTV Vàng bạc Đá quý Ngân hàng TMCP Công thương Việt Nam',
  ]],
  ['cts', ['CTS', 'VBSE', 'Công ty cổ phần Chứng khoán VietinBank', 'Công ty Cổ phần Chứng khoán VietinBank (VBSE)']],
  ['vbi', ['VBI', 'Tổng Công ty Cổ phần Bảo hiểm - Ngân hàng TMCP Công thương Việt Nam', 'Công ty TNHH MTV Bảo hiểm Ngân hàng TMCP Công thương Việt Nam']],
  ['indovina', ['IVB', 'Indovina Bank', 'Ngân hàng TNHH Indovina']],
  ['techcombank', [
    'TCB', 'Techcombank', 'Ngân hàng TMCP Kỹ thương Việt Nam', 'Ngân hàng Thương mại Cổ phần Kỹ thương Việt Nam',
    'TCX', 'Công ty Cổ phần Quản lý Quỹ Kỹ Thương', 'Công ty TNHH Quản lý quỹ Kỹ Thương',
    'Công ty TNHH Một thành viên Quản lý nợ và Khai thác tài sản – Ngân hàng TMCP Kỹ thương Việt Nam',
    'Công ty TNHH MTV Quản lý nợ và Khai thác tài sản-Ngân hàng TMCP Kỹ thương Việt Nam',
    'Công ty Cổ phần Bảo hiểm Nhân thọ Kỹ thương', 'Công ty Cổ phần Bảo hiểm Phi nhân thọ Techcom',
    'Ngân hàng con Techcombank tại Trung tâm Tài chính Quốc tế Việt Nam (VIFC)',
  ]],
  ['tcbs', ['TCBS', 'Công ty Cổ phần Chứng khoán Kỹ Thương']],
  ['cmc', [
    'CMG', 'Tập đoàn Công nghệ CMC', 'Công ty Cổ phần Tập đoàn Công nghệ CMC',
    'Công ty Cổ phần CMC Japan', 'Công ty TNHH CMC Châu Á Thái Bình Dương', 'Công ty TNHH CMC Đà Nẵng',
    'Công ty TNHH Sản xuất và Dịch vụ CMC', 'Công ty TNHH Sản xuất và Thương mại CMC',
    'Viện Nghiên cứu và Ứng dụng Công nghệ CMC', 'Công ty TNHH Đầu tư MVI',
  ]],
  ['cmc-global', ['CMC Global', 'Công ty TNHH CMC Global']],
  ['cmc-ts', ['CMC TS', 'Công ty TNHH Tổng Công ty Công nghệ và Giải pháp CMC', 'Công ty TNHH Công nghệ và Giải pháp CMC Sài Gòn']],
  ['netnam', ['NetNam', 'CTCP NetNam']],
  ['elcom', [
    'ELC', 'Elcom', 'Công ty Cổ phần Công nghệ - Viễn thông Elcom', 'Công ty TNHH Giải pháp phần mềm ELCOM',
    'Công ty Cổ phần ElcomPrime', 'CTCP Elcom Prime', 'CTCP Elcom Plus', 'Công ty TNHH VTS Hải Phòng',
    'Công ty Cổ phần Công nghệ VFT', 'Công ty Cổ phần Datanova Việt Nam', 'Công ty Cổ phần Đầu tư Smartek',
    'Công ty Cổ phần Công nghệ Vật liệu mới Bắc Kạn', 'CTCP Công nghệ VLM Bắc Kạn',
    'CTCP Máy tính và Truyền thông Việt Nam',
  ]],
  ['hapro', ['Hapro', 'Công ty Cổ phần Tập đoàn Thương mại Hà Nội']],
  ['itd', [
    'ITD', 'Công ty Cổ phần Công nghệ Tiên Phong', 'Công ty Cổ phần Công nghệ ITD',
    'Công ty cổ phần giải pháp ITD', 'Công ty Cổ phần In No', 'Công ty TNHH Global - Sitem',
  ]],
  ['glt', ['GLT', 'Công ty cổ phần Kỹ thuật điện Toàn Cầu']],
  ['larion', ['Larion', 'Công ty Cổ phần Tư Vấn và Phát Triển Phần Mềm Larion']],
  ['bestarion', ['Bestarion', 'Công ty Cổ phần Phần mềm Bestarion']],
  ['tantien', ['Tân Tiến', 'Công ty Cổ phần Công nghệ Tự động Tân Tiến']],
  ['ctin', [
    'ICT', 'CTIN', 'Công ty Cổ phần Viễn thông - Tin học Bưu điện', 'Công ty Cổ phần Viễn thông – Tin học Bưu điện',
    'Công ty TNHH MTV Thanh toán Viễn thông Tin học Bưu điện',
  ]],
  ['rail-telecom', ['RTS', 'Công ty Cổ phần Viễn thông - Tín hiệu Đường sắt']],
  ['vietcombank', [
    'VCB', 'Vietcombank', 'Ngân hàng TMCP Ngoại thương Việt Nam', 'Ngân hàng Thương mại Cổ phần Ngoại thương Việt Nam',
    'Công ty Chuyển tiền Vietcombank', 'Công ty TNHH MTV Cho thuê tài chính Vietcombank',
    'Công ty TNHH MTV Kiều hối Vietcombank', 'Công ty TNHH Tài chính Việt Nam - Hồng Kông',
    'Công ty TNHH Vietcombank Tower 198', 'Công ty Liên doanh Vietcombank - Bonday',
    'Công ty TNHH Vietcombank-Bonday-Ben Thanh', 'Ngân hàng TNHH Ngoại thương Việt Nam tại Lào',
  ]],
  ['vcbs', ['VCBS', 'Công ty TNHH Chứng khoán Vietcombank']],
  ['vcbf', ['VCBF', 'Công ty Liên doanh Quản lý quỹ đầu tư chứng khoán Vietcombank']],
  ['vcli', ['VCLI', 'Công ty TNHH Bảo hiểm nhân thọ Vietcombank-Cardiff']],
  ['vcbneo', ['VCBNeo', 'Ngân hàng Thương mại TNHH MTV Ngoại thương Công nghệ số']],
  ['nhnn', ['NHNN', 'SBV', 'Ngân hàng Nhà nước Việt Nam', 'Ngân hàng Nhà nước Việt Nam (SBV)', 'Ngân hàng Nhà nước']],
  ['scic', ['SCIC', 'Tổng công ty Đầu tư và Kinh doanh vốn Nhà nước', 'Công ty TNHH MTV Đầu tư SCIC', 'SIC']],
  ['mizuho', ['Mizuho', 'Mizuho Bank', 'Mizuho Bank, Ltd.', 'Mizuho Bank, Ltd', 'Ngân hàng Mizuho']],
  ['hanabank', ['KEB Hana Bank', 'KEB Hana Bank, Co.,Ltd.', 'Hana Bank']],
  ['mufg', ['MUFG', 'MUFG Bank', 'MUFG Bank, Ltd.', 'The Bank of Tokyo-Mitsubishi UFJ']],
  ['viettel', ['Viettel', 'Tập đoàn Công nghiệp - Viễn thông Quân đội', 'Tập đoàn Công nghiệp - Viễn thông Quân đội (Viettel)', 'Tổng Công ty Cổ phần Đầu tư Quốc tế Viettel', 'Công ty TNHH Nhà nước MTV Thương mại và Xuất nhập khẩu Viettel']],
  ['samsung-sds', ['Samsung SDS', 'Samsung SDS Asia Pacific', 'Samsung SDS Asia Pacific Pte. Ltd.', 'Samsung SDS Asia Pacific Pte.Ltd']],
  ['masan', ['MSN', 'Masan', 'Masan Group', 'Công ty Cổ phần Tập đoàn Masan']],
  ['vnpt', ['VNPT', 'Tập đoàn Bưu chính Viễn thông Việt Nam', 'Tổng công ty Hạ tầng mạng (VNPT Net)']],
  ['vinaphone', ['VinaPhone', 'Tổng công ty Dịch vụ Viễn thông (VinaPhone)']],
  ['mobifone', ['MobiFone', 'Tổng công ty Viễn thông MobiFone', 'Công ty Cổ phần Thanh toán số Mobifone']],
  ['nvidia', ['NVIDIA', 'Tập đoàn NVIDIA', 'NVIDIA Corporation']],
  ['fwd', ['FWD', 'FWD Việt Nam', 'Công ty TNHH Bảo hiểm Nhân thọ FWD Việt Nam']],
  ['manulife', ['Manulife', 'Công ty TNHH Manulife (Việt Nam)']],
  ['vetc', ['VETC', 'Công ty TNHH Thu phí Tự động VETC']],
  ['gic', ['GIC', 'GIC Private Limited', 'Quỹ đầu tư Chính Phủ Singapore']],
  ['ifc', ['IFC', 'International Finance Corporation (World Bank)', 'IFC Capitalization (Equity) Fund, L.P.']],
  ['dragon-capital', ['Dragon Capital', 'Dragon Capital Vietnam Mother Fund', 'VEIL Holdings Limited']],
  ['pyn-elite', ['PYN Elite', 'PYN Elite Fund (Non-Ucits)']],
  ['macquarie', ['Macquarie', 'Macquarie Bank Limited OBU', 'MACQUANE BANK LIMITED']],
  ['geleximco', ['Geleximco', 'Tập đoàn Geleximco - CTCP']],
  ['saigon-newport', ['SNP', 'Tân Cảng Sài Gòn', 'Công ty TNHH MTV - Tổng Công ty Tân Cảng Sài Gòn']],
  ['vn-helicopter', ['VNH', 'Tổng Công ty Trực thăng Việt Nam - Công ty TNHH', 'Chi nhánh Tổng công ty Trực thăng Việt Nam']],
  ['kim-vietnam', ['KIM Vietnam', 'KIM Vietnam Growth Equity Fund']],
  ['vaneck', ['VanEck', 'Market Vectors Vietnam ETF']],
  ['agtex28', ['Agtex 28', 'Công ty TNHH MTV Tổng công ty 28']],
];

const fptPortraits = new Set([
  'truong-gia-binh', 'bui-quang-ngoc', 'do-cao-bao', 'nguyen-van-khoa',
  'jean-charles-belliol', 'hampapur-rangadore-binod', 'toshikazu-nambu', 'tran-thi-hong-linh',
]);

function slug(value = '') {
  return value.normalize('NFD').toLowerCase().replace(/\p{Diacritic}/gu, '')
    .replace(/đ/g, 'd').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
}

function safeImageAttr(node) {
  const raw = node?.attributes?.image_url;
  return typeof raw === 'string' && /^\/images\/[a-z0-9/_.-]+\.(?:webp|png|jpg|jpeg|svg)$/i.test(raw) ? raw : null;
}

const companySlugs = new Map(companies.flatMap(([asset, aliases]) => aliases.map(alias => [slug(alias), asset])));
const companyAsset = node => companySlugs.get(slug(node.ticker || '')) || companySlugs.get(slug(node.label || ''));

export function graphCompanyLogo(node) {
  const direct = safeImageAttr(node);
  if (direct) return direct;
  const asset = node && companyAsset(node);
  return asset ? '/images/graph/' + asset + '.webp' : null;
}

export function graphImages(nodes, edges) {
  const found = new Map();
  const entities = new Map(nodes.map(node => [node.id, node]));
  for (const node of nodes) {
    const direct = safeImageAttr(node);
    if (direct) {
      found.set(node.id, direct);
      continue;
    }
    if (node.type === 'Company') {
      const url = graphCompanyLogo(node);
      if (url) found.set(node.id, url);
    }
  }
  for (const edge of edges) {
    if (edge.ui || edge.contextOnly) continue;
    if (!isPersonnelRelation(edge) && edge.type !== 'OWNS_SHARES' && edge.type !== 'INVOLVES') continue;
    const [left, right] = [entities.get(edge.source), entities.get(edge.target)];
    const person = left?.type === 'Person' ? left : right?.type === 'Person' ? right : null;
    if (!person || found.has(person.id)) continue;
    const company = person === left ? right : left;
    const employer = company?.type === 'Company' ? companyAsset(company) : null;
    const name = slug(person.label || '');
    let asset = employer === 'fpt' && fptPortraits.has(name) ? name : employer ? companyPortraits[employer]?.[name] : null;
    if (!asset && fptPortraits.has(name)) asset = name;
    if (!asset) {
      for (const roster of Object.values(companyPortraits)) {
        if (roster?.[name]) { asset = roster[name]; break; }
      }
    }
    if (asset) found.set(person.id, '/images/graph/' + asset + '.webp');
  }
  return found;
}
