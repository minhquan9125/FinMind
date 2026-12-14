import { Fragment } from 'react';
import { isNumericCell, parseChatBlocks, parseInlineTokens } from './chatMarkdown.js';

function InlineContent({ text, citationAction }) {
  const tokens = parseInlineTokens(text);
  return tokens.map((token, idx) => {
    if (token.type === 'strong') {
      return <strong key={idx} className="font-semibold text-slate-900"><InlineContent text={token.value} citationAction={citationAction} /></strong>;
    }
    if (token.type === 'em') {
      return <em key={idx} className="italic text-slate-700"><InlineContent text={token.value} citationAction={citationAction} /></em>;
    }
    if (token.type === 'code') {
      return <code key={idx} className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">{token.value}</code>;
    }
    if (token.type === 'cite') {
      const onClick = citationAction?.(token.number);
      return onClick ? (
        <button
          key={idx}
          type="button"
          onClick={onClick}
          title={`Xem nguồn tham khảo [${token.number}]`}
          className="research-inline-cite"
        >
          [{token.number}]
        </button>
      ) : (
        <span key={idx} className="research-inline-cite">[{token.number}]</span>
      );
    }
    if (token.type === 'link') {
      return (
        <a
          key={idx}
          href={token.url}
          target="_blank"
          rel="noopener noreferrer"
          className="break-all font-medium text-blue-700 underline hover:text-blue-800"
        >
          {token.label}
        </a>
      );
    }
    return <Fragment key={idx}>{token.value}</Fragment>;
  });
}

export default function ChatMarkdown({ content, citationAction }) {
  const blocks = parseChatBlocks(content);
  if (!blocks.length) {
    return <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">{content}</p>;
  }

  return (
    <div className="research-md space-y-2.5 text-sm leading-relaxed text-slate-900">
      {blocks.map((block, bIdx) => {
        if (block.type === 'heading') {
          return (
            <h3 key={bIdx} className="pt-1 text-sm font-bold text-slate-900">
              <InlineContent text={block.text} citationAction={citationAction} />
            </h3>
          );
        }
        if (block.type === 'table') {
          return (
            <div key={bIdx} className="research-table-scroll my-2 overflow-x-auto rounded-lg border border-slate-200 bg-white">
              <table className="research-md-table w-full border-collapse text-left text-xs sm:text-sm">
                <thead className="bg-slate-50 text-slate-700">
                  <tr>
                    {block.headers.map((header, hIdx) => (
                      <th
                        key={hIdx}
                        style={{ textAlign: block.aligns[hIdx] }}
                        className="border-b border-slate-200 px-3 py-2 font-semibold whitespace-nowrap"
                      >
                        <InlineContent text={header} citationAction={citationAction} />
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {block.rows.map((row, rIdx) => (
                    <tr key={rIdx} className="border-t border-slate-100 even:bg-slate-50/40">
                      {row.map((cell, cIdx) => {
                        const align = block.aligns[cIdx] !== 'left'
                          ? block.aligns[cIdx]
                          : (cIdx > 0 && isNumericCell(cell) ? 'right' : 'left');
                        return (
                          <td
                            key={cIdx}
                            style={{ textAlign: align }}
                            className={`px-3 py-2 align-top ${align === 'right' ? 'tabular-nums whitespace-nowrap font-medium text-slate-900' : 'text-slate-800'}`}
                          >
                            <InlineContent text={cell} citationAction={citationAction} />
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        if (block.type === 'ul') {
          return (
            <ul key={bIdx} className="list-disc space-y-1 pl-5">
              {block.items.map((item, iIdx) => (
                <li key={iIdx} className="break-words">
                  <InlineContent text={item} citationAction={citationAction} />
                </li>
              ))}
            </ul>
          );
        }
        if (block.type === 'ol') {
          return (
            <ol key={bIdx} className="list-decimal space-y-1.5 pl-5" start={block.items[0]?.number || 1}>
              {block.items.map((item, iIdx) => (
                <li key={iIdx} value={item.number} className="break-words">
                  <InlineContent text={item.text} citationAction={citationAction} />
                </li>
              ))}
            </ol>
          );
        }
        if (block.type === 'blockquote') {
          return (
            <blockquote key={bIdx} className="border-l-3 border-blue-300 bg-blue-50/40 py-1.5 pl-3 pr-2 text-slate-700">
              <InlineContent text={block.text} citationAction={citationAction} />
            </blockquote>
          );
        }
        return (
          <p key={bIdx} className="break-words">
            {block.lines.map((line, lIdx) => (
              <Fragment key={lIdx}>
                {lIdx > 0 && <br />}
                <InlineContent text={line} citationAction={citationAction} />
              </Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}
