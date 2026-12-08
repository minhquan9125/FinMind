import { isPersonnelRelation } from './graphPresentation.js';
import { companyPortraits } from './graphPortraits.js';

const companies = [
  ['fpt', ['FPT', 'Công ty Cổ phần FPT', 'FPT Corporation', 'Công ty TNHH Đầu tư FPT', 'Công ty Cổ phần Bán lẻ Kỹ thuật số FPT', 'Công ty Cổ phần Dịch vụ Trực tuyến FPT', 'Công ty Cổ phần Synnex FPT']],
  ['fpt-telecom', ['FOX', 'FPT Telecom', 'Công ty Cổ phần Viễn thông FPT']],
  ['fpt-software', ['FPT Software', 'Công ty TNHH Phần mềm FPT']],
  ['fpt-is', ['FPT IS', 'FPT Information System', 'Công ty TNHH FPT IS', 'Công ty TNHH Hệ thống Thông tin FPT']],
  ['fpt-education', ['FPT Education', 'Công ty TNHH Giáo dục FPT', 'Tổ chức Giáo dục FPT']],
  ['fpt-digital', ['FPT Digital', 'Công ty TNHH FPT Digital']],
  ['fpt-smart-cloud', ['FPT Smart Cloud', 'Công ty TNHH FPT Smart Cloud']],
  ['fpt-securities', ['FTS', 'FPT Securities', 'Công ty Cổ phần Chứng khoán FPT']],
  ['mbbank', ['MBB', 'MB Bank', 'Ngân hàng TMCP Quân đội', 'Ngân hàng Thương mại Cổ phần Quân đội']],
  ['bidv', ['BID', 'BIDV', 'Ngân hàng TMCP Đầu tư và Phát triển Việt Nam', 'Ngân hàng Thương mại Cổ phần Đầu tư và Phát triển Việt Nam']],
  ['vietinbank', [
    'CTG', 'VietinBank', 'Ngân hàng TMCP Công Thương Việt Nam', 'Ngân hàng Thương mại Cổ phần Công Thương Việt Nam',
    'Công ty Cổ phần Chứng khoán VietinBank (VBSE)', 'Ngân hàng TNHH Công thương Việt Nam tại Lào',
    'Ngân hàng TNHH Indovina', 'Công ty Cho thuê tài chính TNHH MTV Ngân hàng TMCP Công thương Việt Nam',
    'Công ty TNHH MTV Chuyển tiền Toàn cầu - Ngân hàng TMCP Công thương Việt Nam',
    'Công ty TNHH MTV Quản lý Quỹ Ngân hàng TMCP Công thương Việt Nam',
    'Công ty TNHH MTV Quản lý nợ và Khai thác Tài sản Ngân hàng TMCP Công thương Việt Nam',
    'Công ty TNHH MTV Vàng bạc Đá quý Ngân hàng TMCP Công thương Việt Nam',
    'Tổng Công ty Cổ phần Bảo hiểm - Ngân hàng TMCP Công thương Việt Nam',
  ]],
  ['techcombank', [
    'TCB', 'Techcombank', 'Ngân hàng TMCP Kỹ thương Việt Nam', 'Ngân hàng Thương mại Cổ phần Kỹ thương Việt Nam',
    'TCX', 'TCBS', 'Công ty Cổ phần Chứng khoán Kỹ Thương', 'Công ty Cổ phần Quản lý Quỹ Kỹ Thương',
    'Công ty TNHH Một thành viên Quản lý nợ và Khai thác tài sản – Ngân hàng TMCP Kỹ thương Việt Nam',
  ]],
  ['cmc', ['CMG', 'Tập đoàn Công nghệ CMC', 'Công ty Cổ phần Tập đoàn Công nghệ CMC']],
  ['elcom', ['ELC', 'Elcom', 'Công ty Cổ phần Công nghệ - Viễn thông Elcom', 'Công ty TNHH Giải pháp phần mềm ELCOM', 'Công ty Cổ phần ElcomPrime']],
  ['itd', ['ITD', 'Công ty Cổ phần Công nghệ Tiên Phong', 'Công ty Cổ phần Công nghệ ITD']],
  ['ctin', ['ICT', 'CTIN', 'Công ty Cổ phần Viễn thông - Tin học Bưu điện', 'Công ty Cổ phần Viễn thông – Tin học Bưu điện']],
  ['vietcombank', ['VCB', 'Vietcombank', 'Ngân hàng TMCP Ngoại thương Việt Nam', 'Ngân hàng Thương mại Cổ phần Ngoại thương Việt Nam']],
  ['nhnn', ['NHNN', 'SBV', 'Ngân hàng Nhà nước Việt Nam', 'Ngân hàng Nhà nước']],
  ['scic', ['SCIC', 'Tổng công ty Đầu tư và Kinh doanh vốn Nhà nước', 'Công ty TNHH MTV Đầu tư SCIC', 'SIC']],
  ['mizuho', ['Mizuho', 'Mizuho Bank', 'Mizuho Bank, Ltd.', 'Ngân hàng Mizuho']],
  ['hanabank', ['KEB Hana Bank', 'Hana Bank']],
  ['mufg', ['MUFG', 'MUFG Bank', 'MUFG Bank, Ltd.']],
  ['viettel', ['Viettel', 'Tập đoàn Công nghiệp - Viễn thông Quân đội', 'Tổng Công ty Cổ phần Đầu tư Quốc tế Viettel']],
  ['samsung-sds', ['Samsung SDS', 'Samsung SDS Asia Pacific', 'Samsung SDS Asia Pacific Pte. Ltd.']],
  ['masan', ['MSN', 'Masan', 'Masan Group', 'Công ty Cổ phần Tập đoàn Masan']],
  ['vnpt', ['VNPT', 'Tập đoàn Bưu chính Viễn thông Việt Nam']],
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
