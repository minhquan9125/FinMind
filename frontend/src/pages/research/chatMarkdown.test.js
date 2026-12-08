import test from 'node:test';
import assert from 'node:assert/strict';
import { isNumericCell, parseChatBlocks, parseInlineTokens } from './chatMarkdown.js';

test('parses markdown financial tables, bold sections, lists, links and inline citations safely', () => {
  const md = [
    '**1. Doanh thu và lợi nhuận FPT**',
    '| Chỉ tiêu | Năm 2024 | Năm 2025 |',
    '| --- | ---: | ---: |',
    '| Doanh thu thuần | 62.849 tỷ | 75.120 tỷ [1] |',
    '| LNST | 9.420 tỷ | 11.230 tỷ [2] |',
    '',
    '- Tăng trưởng tốt ở mảng AI toàn cầu.',
    'Nguồn gốc: https://cafef.vn/co-phieu-fpt-188261204151710124.chn.',
  ].join('\n');

  const blocks = parseChatBlocks(md);
  assert.equal(blocks[0].type, 'paragraph');
  assert.equal(blocks[1].type, 'table');
  assert.deepEqual(blocks[1].headers, ['Chỉ tiêu', 'Năm 2024', 'Năm 2025']);
  assert.equal(blocks[1].rows.length, 2);
  assert.equal(blocks[2].type, 'ul');
  assert.equal(isNumericCell('75.120 tỷ [1]'), true);

  const tokens = parseInlineTokens('Đạt **75.120 tỷ** [1] tại https://cafef.vn/tin.chn.');
  assert.ok(tokens.some(t => t.type === 'strong' && t.value === '75.120 tỷ'));
  assert.ok(tokens.some(t => t.type === 'cite' && t.number === 1));
  assert.ok(tokens.some(t => t.type === 'link' && t.url === 'https://cafef.vn/tin.chn'));
});

test('strips raw GRAPH/VECTOR prefixes and rejects javascript links', () => {
  const blocks = parseChatBlocks('GRAPH: Ông Trương Gia Bình là Chủ tịch HĐQT [1].');
  assert.equal(blocks[0].lines[0], 'Ông Trương Gia Bình là Chủ tịch HĐQT [1].');

  const unsafe = parseInlineTokens('[bấm](javascript:alert(1))');
  assert.ok(unsafe.every(t => t.type !== 'link'));
});
