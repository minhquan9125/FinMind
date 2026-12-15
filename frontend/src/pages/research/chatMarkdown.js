import { safeSourceUrl } from './citationView.js';

function cleanLine(raw) {
  return String(raw || '').replace(/^(?:GRAPH|VECTOR|BOTH):\s+/i, '');
}

function splitTableCells(line) {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '');
  return trimmed.split('|').map(cell => cell.trim());
}

function isTableSeparator(line) {
  const trimmed = line.trim();
  if (!trimmed.includes('|')) return false;
  const cells = splitTableCells(trimmed);
  return cells.length >= 2 && cells.every(cell => /^:?-{2,}:?$/.test(cell));
}

function parseAlignments(separatorLine, count) {
  const cells = splitTableCells(separatorLine);
  return Array.from({ length: count }, (_, idx) => {
    const raw = cells[idx] || '';
    if (raw.startsWith(':') && raw.endsWith(':')) return 'center';
    if (raw.endsWith(':')) return 'right';
    return 'left';
  });
}

export function isNumericCell(text) {
  const s = String(text || '').trim();
  if (!s || s === '—' || s === '-') return false;
  return /^[+-]?[\d.,]+(?:\s*(?:%|tỷ|triệu|nghìn|ngàn|đồng|VND|USD|cp|cổ phiếu|lần|điểm))?(?:\s*\[\d+\])*$/i.test(s);
}

/**
 * Parse assistant answer text into safe structured blocks:
 * heading, table, ul, ol, blockquote, paragraph.
 */
export function parseChatBlocks(rawText) {
  let text = String(rawText ?? '').replace(/\r\n/g, '\n').replace(/\\r\\n/g, '\n');
  if (!text.includes('\n') && text.includes('\\n')) {
    text = text.replace(/\\n/g, '\n');
  } else if (text.includes('\\n')) {
    text = text
      .replace(/\\n\\n/g, '\n\n')
      .replace(/\\n(?=\s*[#|*>-]|\s*\d+\.\s)/g, '\n')
      .replace(/\|\s*\\n\s*\|/g, '|\n|');
  }
  text = text.trim();
  if (!text) return [];
  const lines = text.split('\n');
  const blocks = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!trimmed) {
      i += 1;
      continue;
    }

    // Markdown pipe table: header row + separator row
    if (
      trimmed.includes('|') &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1])
    ) {
      const headers = splitTableCells(trimmed);
      if (headers.length >= 2) {
        const aligns = parseAlignments(lines[i + 1], headers.length);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim().includes('|') && !isTableSeparator(lines[i])) {
          const cells = splitTableCells(lines[i]);
          const normalized = Array.from({ length: headers.length }, (_, idx) => cells[idx] ?? '');
          rows.push(normalized);
          i += 1;
        }
        blocks.push({ type: 'table', headers, aligns, rows });
        continue;
      }
    }

    // Heading (#, ##, ###)
    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      blocks.push({
        type: 'heading',
        level: Math.min(headingMatch[1].length, 4),
        text: cleanLine(headingMatch[2].trim()),
      });
      i += 1;
      continue;
    }

    // Unordered list (-, *, •)
    if (/^(?:[-*•])\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^(?:[-*•])\s+/.test(lines[i].trim())) {
        items.push(cleanLine(lines[i].trim().replace(/^(?:[-*•])\s+/, '')));
        i += 1;
      }
      blocks.push({ type: 'ul', items });
      continue;
    }

    // Ordered list (1. , 2. ) — only when NOT bold standalone section header like **1. Question**
    if (/^\d+\.\s+/.test(trimmed) && !/^\*\*\d+\..*\*\*$/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim()) && !/^\*\*\d+\..*\*\*$/.test(lines[i].trim())) {
        const m = lines[i].trim().match(/^(\d+)\.\s+(.+)$/);
        if (m) items.push({ number: Number(m[1]), text: cleanLine(m[2]) });
        i += 1;
      }
      blocks.push({ type: 'ol', items });
      continue;
    }

    // Blockquote (> ...)
    if (/^>\s?/.test(trimmed)) {
      const quoteLines = [];
      while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''));
        i += 1;
      }
      blocks.push({ type: 'blockquote', text: quoteLines.join('\n') });
      continue;
    }

    // Paragraph (coalesce consecutive plain lines, preserving intentional line breaks)
    const paraLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !(lines[i].trim().includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) &&
      !/^#{1,4}\s+/.test(lines[i].trim()) &&
      !/^(?:[-*•])\s+/.test(lines[i].trim()) &&
      !(/^\d+\.\s+/.test(lines[i].trim()) && !/^\*\*\d+\..*\*\*$/.test(lines[i].trim())) &&
      !/^>\s?/.test(lines[i].trim())
    ) {
      paraLines.push(cleanLine(lines[i]));
      i += 1;
    }
    blocks.push({ type: 'paragraph', lines: paraLines });
  }

  return blocks;
}

const INLINE_PATTERN = /(\*\*[^*\n]+?\*\*|\*[^*\s][^*\n]*?[^*\s]\*|\*[^*\s]\*|`[^`\n]+?`|\[[^\]]+?\]\(https?:\/\/[^\s)]+\)|https?:\/\/[^\s<>)"']+|\[\d{1,2}\])/g;

/**
 * Tokenize inline text into text, strong, em, code, link, and cite tokens.
 */
export function parseInlineTokens(text) {
  const input = String(text ?? '');
  if (!input) return [];
  const tokens = [];
  let lastIndex = 0;

  for (const match of input.matchAll(INLINE_PATTERN)) {
    const idx = match.index ?? 0;
    if (idx > lastIndex) {
      tokens.push({ type: 'text', value: input.slice(lastIndex, idx) });
    }
    const raw = match[0];
    if (raw.startsWith('**') && raw.endsWith('**') && raw.length > 4) {
      tokens.push({ type: 'strong', value: raw.slice(2, -2) });
    } else if (raw.startsWith('*') && raw.endsWith('*') && !raw.startsWith('**') && raw.length > 2) {
      tokens.push({ type: 'em', value: raw.slice(1, -1) });
    } else if (raw.startsWith('`') && raw.endsWith('`') && raw.length > 2) {
      tokens.push({ type: 'code', value: raw.slice(1, -1) });
    } else if (/^\[\d{1,2}\]$/.test(raw)) {
      const num = Number(raw.slice(1, -1));
      if (num > 0) tokens.push({ type: 'cite', number: num, value: raw });
      else tokens.push({ type: 'text', value: raw });
    } else if (raw.startsWith('[')) {
      const linkMatch = raw.match(/^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/);
      const safe = linkMatch ? safeSourceUrl(linkMatch[2]) : null;
      if (linkMatch && safe) {
        tokens.push({ type: 'link', label: linkMatch[1], url: safe });
      } else {
        tokens.push({ type: 'text', value: raw });
      }
    } else if (/^https?:\/\//i.test(raw)) {
      // Trim trailing sentence punctuation like '.', ',', ';', ':'
      const trimmedUrl = raw.replace(/[.,;:!?]+$/, '');
      const trailing = raw.slice(trimmedUrl.length);
      const safe = safeSourceUrl(trimmedUrl);
      if (safe) {
        tokens.push({ type: 'link', label: trimmedUrl, url: safe });
        if (trailing) tokens.push({ type: 'text', value: trailing });
      } else {
        tokens.push({ type: 'text', value: raw });
      }
    } else {
      tokens.push({ type: 'text', value: raw });
    }
    lastIndex = idx + raw.length;
  }

  if (lastIndex < input.length) {
    tokens.push({ type: 'text', value: input.slice(lastIndex) });
  }
  return tokens;
}
