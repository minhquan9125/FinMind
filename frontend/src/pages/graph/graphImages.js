import { isPersonnelRelation } from './graphPresentation.js';
import { companyPortraits } from './graphPortraits.js';

const companies = [
  ['fpt', ['FPT', 'Công ty Cổ phần FPT', 'FPT Corporation']],
  ['fpt-telecom', ['FOX', 'FPT Telecom', 'Công ty Cổ phần Viễn thông FPT']],
  ['fpt-software', ['FPT Software', 'Công ty TNHH Phần mềm FPT']],
  ['fpt-is', ['FPT IS', 'FPT Information System', 'Công ty TNHH FPT IS', 'Công ty TNHH Hệ thống Thông tin FPT']],
  ['fpt-education', ['FPT Education', 'Công ty TNHH Giáo dục FPT', 'Tổ chức Giáo dục FPT']],
  ['fpt-digital', ['FPT Digital', 'Công ty TNHH FPT Digital']],
  ['fpt-smart-cloud', ['FPT Smart Cloud', 'Công ty TNHH FPT Smart Cloud']],
  ['fpt-securities', ['FTS', 'FPT Securities', 'Công ty Cổ phần Chứng khoán FPT']],
  ['mbbank', ['MBB', 'MB Bank', 'Ngân hàng TMCP Quân đội', 'Ngân hàng Thương mại Cổ phần Quân đội']],
  ['bidv', ['BID', 'BIDV', 'Ngân hàng TMCP Đầu tư và Phát triển Việt Nam', 'Ngân hàng Thương mại Cổ phần Đầu tư và Phát triển Việt Nam']],
  ['vietinbank', ['CTG', 'VietinBank', 'Ngân hàng TMCP Công Thương Việt Nam', 'Ngân hàng Thương mại Cổ phần Công Thương Việt Nam']],
  ['techcombank', ['TCB', 'Techcombank', 'Ngân hàng TMCP Kỹ thương Việt Nam', 'Ngân hàng Thương mại Cổ phần Kỹ thương Việt Nam']],
  ['cmc', ['CMG', 'Tập đoàn Công nghệ CMC', 'Công ty Cổ phần Tập đoàn Công nghệ CMC']],
  ['elcom', ['ELC', 'Elcom', 'Công ty Cổ phần Công nghệ - Viễn thông Elcom']],
  ['itd', ['ITD', 'Công ty Cổ phần Công nghệ Tiên Phong', 'Công ty Cổ phần Công nghệ ITD']],
  ['ctin', ['ICT', 'CTIN', 'Công ty Cổ phần Viễn thông - Tin học Bưu điện']],
  ['vietcombank', ['VCB', 'Vietcombank', 'Ngân hàng TMCP Ngoại thương Việt Nam', 'Ngân hàng Thương mại Cổ phần Ngoại thương Việt Nam']],
];

const fptPortraits = new Set([
  'truong-gia-binh', 'bui-quang-ngoc', 'do-cao-bao', 'nguyen-van-khoa',
  'jean-charles-belliol', 'hampapur-rangadore-binod', 'toshikazu-nambu', 'tran-thi-hong-linh',
]);

function slug(value = '') {
  return value.normalize('NFD').toLowerCase().replace(/\p{Diacritic}/gu, '')
    .replace(/đ/g, 'd').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
}

const companySlugs = new Map(companies.flatMap(([asset, aliases]) => aliases.map(alias => [slug(alias), asset])));
const companyAsset = node => companySlugs.get(slug(node.ticker || '')) || companySlugs.get(slug(node.label || ''));

export function graphCompanyLogo(node) {
  const asset = node && companyAsset(node);
  return asset ? '/images/graph/' + asset + '.webp' : null;
}

export function graphImages(nodes, edges) {
  const found = new Map();
  const entities = new Map(nodes.map(node => [node.id, node]));
  for (const node of nodes) {
    if (node.type !== 'Company') continue;
    const url = graphCompanyLogo(node);
    if (url) found.set(node.id, url);
  }
  for (const edge of edges) {
    if (edge.ui || edge.contextOnly || !isPersonnelRelation(edge)) continue;
    const [left, right] = [entities.get(edge.source), entities.get(edge.target)];
    const person = left?.type === 'Person' ? left : right?.type === 'Person' ? right : null;
    const company = person === left ? right : left;
    if (!person || company?.type !== 'Company') continue;
    const employer = companyAsset(company);
    const name = slug(person.label || '');
    const asset = employer === 'fpt' && fptPortraits.has(name) ? name : companyPortraits[employer]?.[name];
    if (asset) found.set(person.id, '/images/graph/' + asset + '.webp');
  }
  return found;
}
