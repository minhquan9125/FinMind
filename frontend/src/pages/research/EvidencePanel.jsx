import { useLayoutEffect, useRef } from 'react';
import AppIcon from '../../shared/ui/AppIcon.jsx';
import { citationView } from './citationView.js';

export default function EvidencePanel({ result, question, request }) {
  const sources = citationView(result);
  const panel = useRef(null);
  const highlightedCitation = request?.citationNumber;

  useLayoutEffect(() => {
    if (!request || !panel.current?.getClientRects().length) return;
    const scroller = panel.current.parentElement;
    const card = panel.current.querySelector('[data-highlighted]');
    const passage = card?.querySelector('.desk-evidence-passage');
    if (passage) passage.open = true;
    let top = 0;
    if (card) {
      top = scroller.scrollTop + card.getBoundingClientRect().top - scroller.getBoundingClientRect().top - 12;
    }
    const behavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
    scroller.scrollTo({ top, behavior });
  }, [request, result]);

  return <div ref={panel} className="desk-evidence-content">
    <header><div className="desk-preview-kicker">Đối chiếu bằng chứng</div><h2>Nguồn tham khảo <span>{sources.length}</span></h2><p>{question || 'Nguồn của câu trả lời sẽ xuất hiện tại đây.'}</p></header>
    {sources.length ? <div className="desk-evidence-list">{sources.map(source => {
      const isHighlighted = highlightedCitation != null && source.citationNumber === highlightedCitation;
      return <article
        key={source.id}
        data-highlighted={isHighlighted ? '' : undefined}
        className="desk-evidence-card"
      >
        <div className="desk-evidence-number">
          <span>{source.citationNumber ? `[${source.citationNumber}]` : '—'}</span>
          <small>{source.used ? 'Được trích dẫn' : 'Nguồn đối chiếu'}{source.publisher ? ` · ${source.publisher}` : ''}</small>
        </div>
        <h3>{source.title}</h3>{source.location && <p className="desk-evidence-location">{source.location}</p>}
        {source.sourceNote && <p className="desk-evidence-location">{source.sourceNote}</p>}
        {source.passage && <details className="desk-evidence-passage"><summary>Xem đoạn bằng chứng</summary><blockquote>{source.passage}</blockquote></details>}
        {source.rows.length > 0 && <details className="desk-source-locator"><summary>Vị trí dữ liệu</summary><p>{source.rows.join(', ')}</p></details>}
        {source.url && <a href={source.url} target="_blank" rel="noopener noreferrer">Mở nguồn gốc <AppIcon name="external" /></a>}
        {source.documentLinks.map((link, index) => <a key={index} href={link.url} target="_blank" rel="noopener noreferrer">{link.title}{link.page != null ? ` · Trang ${link.page}` : ''} <AppIcon name="external" /></a>)}
        {!source.url && !source.documentLinks.length && <p className="desk-evidence-location">Tài liệu lưu trữ nội bộ trong kho dữ liệu FinMind.</p>}
      </article>;
    })}</div> : <div className="desk-evidence-empty"><AppIcon name="document" /><h3>Đọc câu trả lời cùng nguồn</h3><p>Khi câu trả lời có tài liệu tham khảo, chọn “Xem nguồn” hoặc bấm vào số trích dẫn [1] để đối chiếu nội dung, vị trí và liên kết gốc.</p></div>}
    <footer><AppIcon name="shield" /><p>Đối chiếu kỳ báo cáo và đơn vị tính trong nguồn trước khi sử dụng số liệu.</p></footer>
  </div>;
}
