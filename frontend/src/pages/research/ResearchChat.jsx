import EvidencePanel from "./EvidencePanel.jsx";
import ChatMarkdown from "./ChatMarkdown.jsx";
import { sourceInspection } from './sourceInspection.js';
import { historyPinsKey, loadHistoryPins, toggleHistoryPin, sortPinnedHistory } from './historyPins.js';
import { stopRequest } from './stopRequest.js';
import { useEffect, useRef, useState } from "react";
import { useAuth } from "../../shared/context/AuthContext.jsx";
import { Link, useSearchParams } from "../../app/router.jsx";
import { Drawer } from "../../shared/ui/index.js";
import { createSession, listSessions, getSession, sendSynchronizedMessage, resumeSession, deleteSession, exportSession, saveFile } from "./chatApi.js";
import { citationView, modeLabel } from './citationView.js';
import { clarificationChoices } from './clarificationView.js';
import ResearchIcon from "./ResearchIcon.jsx";
import ChatActivity from './ChatActivity.jsx';
import { navigateQuestionHistory } from './questionHistory.js';
import { cleanContextBanner, scopeChips, outcomeNotice, followUps } from './scopeView.js';

const statusLabels = {
  ASK_CLARIFICATION: "Cần làm rõ",
  CLARIFICATION_STALLED: "Cần chọn thông tin cụ thể",
  EVIDENCE_READY: "Đã đối chiếu nguồn",
  DRAFT_READY: "Câu trả lời có nguồn",
  SOURCE_EXTRACT_FALLBACK: "Câu trả lời từ nguồn",
  INSUFFICIENT_EVIDENCE: "Chưa đủ bằng chứng",
  SYSTEM_UNAVAILABLE: "Lỗi tạm thời",
  BUDGET_EXCEEDED: "Đã chạm giới hạn",
  NO_DATA: "Chưa đủ bằng chứng",
  ERROR: "Lỗi tạm thời",
  UNSUPPORTED: "Ngoài phạm vi",
  GREETING: "Trợ lý FinMind",
};

const NON_ANSWER_STATUSES = new Set([
  "ASK_CLARIFICATION",
  "CLARIFICATION_STALLED",
  "INSUFFICIENT_EVIDENCE",
  "SYSTEM_UNAVAILABLE",
  "BUDGET_EXCEEDED",
  "NO_DATA",
  "ERROR",
  "UNSUPPORTED",
]);

function assistantBadgeLabel(result) {
  if (!result) return "FinMind";
  const ansStatus = result.answering?.status;
  const topStatus = result.status;
  if (ansStatus && NON_ANSWER_STATUSES.has(ansStatus)) return statusLabels[ansStatus] || "FinMind";
  if (topStatus && NON_ANSWER_STATUSES.has(topStatus)) return statusLabels[topStatus] || "FinMind";
  const mode = result.answering?.manifest?.response_mode;
  if (mode === "AI_ANALYST") return "Phân tích AI có nguồn";
  if (mode === "SESSION_SUMMARY") return "Tổng hợp hội thoại";
  if (mode === "COMPOUND") return "Câu trả lời đa ý có nguồn";
  if (mode === "NEWS_LIST") return "Tin tức";
  if (result.scope?.source_type === "PRICE") return "Giá cổ phiếu";
  if (ansStatus && statusLabels[ansStatus]) return statusLabels[ansStatus];
  if (topStatus && statusLabels[topStatus]) return statusLabels[topStatus];
  return "FinMind";
}

function buildPrefillFromParams(params) {
  const explicitQuestion = (params.get("question") || "").trim();
  if (explicitQuestion) return explicitQuestion;
  const company = (params.get("company") || "").trim().toUpperCase();
  const period = (params.get("period") || "").trim();
  if (company && /^[A-Z0-9]{2,10}$/.test(company)) {
    return period ? `Phân tích tình hình tài chính ${company} kỳ ${period}` : `Giới thiệu tổng quan về ${company}`;
  }
  return "";
}

function formatSavedAt(value) {
  if (!value) return "Vừa lưu";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "Vừa lưu" : parsed.toLocaleString("vi-VN");
}

const empty = owner => ({ owner, snapshot: null, history: [], error: null, historyError: null,
  loading: false, loadingKind: 'chat', historyLoading: false, stopped: false });
const storageKey = owner => `chat_active_${owner}`;
function stored(owner, value) {
  try {
    if (value === undefined) return sessionStorage.getItem(storageKey(owner));
    if (value === null) sessionStorage.removeItem(storageKey(owner));
    else sessionStorage.setItem(storageKey(owner), value);
  } catch { return null; }
}

export default function ResearchChat({ historyOpen, onHistoryClose, resetKey = 0,
  onHistoryCount, onBusyChange }) {
  const { user, isLoading: authLoading } = useAuth();
  const owner = user?.id || null;
  const [params, setParams] = useSearchParams();
  const prefill = buildPrefillFromParams(params);
  const autoSubmitRequested = params.get("autosubmit") === "1";
  const [model, setModel] = useState(() => empty(owner));
  const [pending, setPending] = useState(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  async function downloadChat(format) {
    const id = model.snapshot?.session_id;
    if (!id) return;
    setExporting(true);
    setExportError("");
    try { saveFile(await exportSession(id, format)); }
    catch (error) { setExportError(error.message); }
    finally { setExporting(false); }
  }
  const [sourceSelection, setSourceSelection] = useState(null);
  const [highlightedCitation, setHighlightedCitation] = useState(null);
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [pins, setPins] = useState({ owner: null, ids: [], error: null });
  const pinView = pins.owner === owner ? pins : { ids: [], error: null };
  useEffect(() => {
    const reload = () => setPins({ owner, ...loadHistoryPins(owner) });
    reload();
    const changed = event => {
      if (event.key === null || event.key === historyPinsKey(owner)) reload();
    };
    window.addEventListener('storage', changed);
    return () => window.removeEventListener('storage', changed);
  }, [owner]);
  function togglePin(id) {
    setPins({ owner, ...toggleHistoryPin(owner, id) });
  }
  const [draft, setDraft] = useState({ owner, text: prefill });
  const generation = useRef(0);
  const busy = useRef(false);
  const activeRequest = useRef(null);
  const needsSync = useRef(false);
  const previousReset = useRef(resetKey);
  const scroll = useRef(null);
  const lastMessageRef = useRef(null);
  const prevMsgCount = useRef(0);
  const evidenceAsideRef = useRef(null);
  const composer = useRef(null);
  const questionHistory = useRef(null);
  const autoSubmittedRef = useRef("");
  const view = model.owner === owner ? model : empty(owner);
  const input = draft.owner === owner ? draft.text : "";
  const snapshot = view.snapshot;
  const lastResult = [...(snapshot?.messages || [])].reverse().find(m => m.role !== "user" && m.result)?.result;
  const chips = scopeChips(lastResult);
  const inspection = sourceInspection(snapshot, sourceSelection, owner);
  const { result: inspectedResult, question: inspectedQuestion } = inspection;

  useEffect(() => {
    setSourcesOpen(false);
    setSourceSelection(null);
    setHighlightedCitation(null);
    setExportError("");
  }, [owner, snapshot?.session_id]);

  function inspectSources(index, citationNumber = null) {
    if (!snapshot) return;
    setSourceSelection({ owner, session: snapshot.session_id, index });
    setHighlightedCitation(citationNumber);
    if (window.matchMedia('(max-width: 1100px)').matches) {
      setSourcesOpen(true);
    } else if (citationNumber == null && evidenceAsideRef.current) {
      evidenceAsideRef.current.scrollTo?.({ top: 0, behavior: 'smooth' });
    }
  }

  useEffect(() => {
    if (!composer.current) return;
    composer.current.style.height = 'auto';
    composer.current.style.height = `${Math.min(composer.current.scrollHeight, 144)}px`;
  }, [input]);

  const valid = epoch => generation.current === epoch;
  function adopt(data) {
    setModel(previous => ({ ...previous, snapshot: data }));
    stored(owner, data.session_id);
  }
  async function refreshHistory(epoch) {
    if (!owner || !valid(epoch)) return;
    setModel(previous => ({ ...previous, historyLoading: true, historyError: null }));
    try {
      const data = await listSessions();
      if (!valid(epoch)) return;
      setModel(previous => ({ ...previous, history: data.items, historyLoading: false }));
      onHistoryCount?.(data.items.length);
    } catch (error) {
      if (valid(epoch)) setModel(previous => ({ ...previous, historyError: error, historyLoading: false }));
    }
  }
  async function run(operation, kind = "chat") {
    if (!owner || authLoading || busy.current) return;
    const epoch = generation.current;
    const controller = new AbortController();
    activeRequest.current = controller;
    busy.current = true;
    onBusyChange?.(true);
    setModel(previous => ({ ...previous, loading: true, loadingKind: kind, error: null, stopped: false }));
    try { await operation(epoch, controller.signal); }
    catch (error) {
      if (valid(epoch)) setModel(previous => ({ ...previous, error: kind === "history" ? previous.error : error,
        historyError: kind === "history" ? error : previous.historyError }));
    } finally {
      if (valid(epoch)) {
        activeRequest.current = null;
        busy.current = false;
        onBusyChange?.(false);
        setModel(previous => ({ ...previous, loading: false }));
      }
    }
  }
  function stopQuestion(event) {
    event.preventDefault();
    if (!activeRequest.current || view.loadingKind !== 'chat') return;
    generation.current++;
    stopRequest(event, activeRequest.current);
    activeRequest.current = null;
    needsSync.current = true;
    busy.current = false;
    onBusyChange?.(false);
    setModel(previous => ({ ...previous, loading: false, historyLoading: false, error: null, stopped: true }));
    requestAnimationFrame(() => composer.current?.focus());
  }
  useEffect(() => {
    const epoch = ++generation.current;
    questionHistory.current = null;
    busy.current = false;
    setModel(empty(owner));
    setDraft({ owner, text: prefill });
    setExportError("");
    onHistoryCount?.(0);
    onBusyChange?.(false);
    if (owner && !authLoading) {
      // If arriving with an explicit cross-page question/company query, start fresh instead of polluting an unrelated old session.
      const id = prefill ? null : stored(owner);
      if (prefill) stored(owner, null);
      if (id) {
        busy.current = true;
        onBusyChange?.(true);
        setModel(previous => ({ ...previous, loading: true, loadingKind: 'history' }));
        getSession(id).then(data => { if (valid(epoch)) adopt(data); })
          .catch(error => {
            if (!valid(epoch)) return;
            if (error.status === 404) stored(owner, null);
            setModel(previous => ({ ...previous, error }));
          }).finally(() => {
            if (!valid(epoch)) return;
            busy.current = false;
            onBusyChange?.(false);
            setModel(previous => ({ ...previous, loading: false }));
          });
      }
      void refreshHistory(epoch);
    }
    return () => { generation.current++; activeRequest.current?.abort(); activeRequest.current = null; busy.current = false; onBusyChange?.(false); };
  }, [owner, authLoading]);

  useEffect(() => {
    if (previousReset.current === resetKey) return;
    previousReset.current = resetKey;
    questionHistory.current = null;
    generation.current++;
    activeRequest.current?.abort();
    activeRequest.current = null;
    needsSync.current = false;
    busy.current = false;
    if (owner) stored(owner, null);
    setPending(null);
    setExportError("");
    setModel(previous => ({ ...empty(owner), history: previous.owner === owner ? previous.history : [] }));
    setDraft({ owner, text: "" });
    onBusyChange?.(false);
    requestAnimationFrame(() => composer.current?.focus());
  }, [resetKey]);

  useEffect(() => { if (historyOpen && owner) void refreshHistory(generation.current); }, [historyOpen, owner]);

  // Smart scroll: scroll to bottom when sending, or bring the start of a newly arrived answer into view
  useEffect(() => {
    const container = scroll.current;
    if (!container) return;
    const count = snapshot?.messages?.length || 0;
    if (pending !== null || view.error) {
      container.scrollTop = container.scrollHeight;
    } else if (count !== prevMsgCount.current) {
      if (count > prevMsgCount.current && lastMessageRef.current) {
        lastMessageRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      } else {
        container.scrollTop = container.scrollHeight;
      }
    }
    prevMsgCount.current = count;
  }, [snapshot?.messages?.length, pending, view.error]);

  // Handle cross-page prefill & optional autosubmit
  useEffect(() => {
    if (!prefill) return;
    setDraft({ owner, text: prefill });
    const key = `${owner}:${prefill}:${autoSubmitRequested ? '1' : '0'}`;
    if (owner && !authLoading && autoSubmitRequested && autoSubmittedRef.current !== key && !busy.current) {
      autoSubmittedRef.current = key;
      setParams(previous => {
        const next = new URLSearchParams(previous);
        for (const k of ["question", "company", "period", "autosubmit"]) next.delete(k);
        return next;
      }, { replace: true });
      submitText(prefill, { forceNewSession: true });
    }
  }, [prefill, autoSubmitRequested, owner, authLoading]);

  function submit(event) {
    event.preventDefault();
    submitText(input.trim());
  }
  function submitText(raw, options = {}) {
    const text = (raw || "").trim();
    if (!text) return;
    if (params.has("question") || params.has("company") || params.has("period") || params.has("autosubmit")) {
      setParams(previous => {
        const next = new URLSearchParams(previous);
        for (const k of ["question", "company", "period", "autosubmit"]) next.delete(k);
        return next;
      }, { replace: true });
    }
    void run(async (epoch, signal) => {
      setPending(text);
      setDraft({ owner, text: "" });
      let current = options.forceNewSession ? null : snapshot;
      if (current && needsSync.current) {
        current = await getSession(current.session_id, signal);
        if (!valid(epoch)) return;
        adopt(current);
        needsSync.current = false;
      }
      if (!current) {
        current = await createSession(signal);
        if (!valid(epoch)) return;
        adopt(current);
      }
      const next = await sendSynchronizedMessage(current, text, signal, latest => {
        if (!valid(epoch)) return;
        adopt(latest);
        needsSync.current = false;
      });
      if (!valid(epoch)) return;
      adopt(next);
      setDraft({ owner, text: "" });
      questionHistory.current = null;
      void refreshHistory(epoch);
    });
  }
  useEffect(() => {
    if (view.loading) return;
    if (pending !== null) {
      if (view.error || view.stopped) setDraft({ owner, text: pending });
      setPending(null);
      requestAnimationFrame(() => composer.current?.focus());
    }
  }, [view.loading]);

  function resume(id) {
    questionHistory.current = null;
    setExportError("");
    void run(async epoch => {
      const next = await resumeSession(id);
      if (!valid(epoch)) return;
      adopt(next);
      setDraft({ owner, text: "" });
      onHistoryClose?.();
      void refreshHistory(epoch);
    }, "history");
  }
  async function remove(item) {
    if (!window.confirm(`Xóa hội thoại "${item.preview || "Phiên chưa có câu hỏi"}"? Không thể khôi phục.`)) return;
    const epoch = generation.current;
    setModel(previous => ({ ...previous, historyLoading: true, historyError: null }));
    try {
      try { await deleteSession(item.session_id); }
      catch (error) { if (error.status !== 404) throw error; }
      if (!valid(epoch)) return;
      if (pinView.ids.includes(item.session_id)) togglePin(item.session_id);
      if (snapshot?.session_id === item.session_id) {
        stored(owner, null);
        questionHistory.current = null;
        setExportError("");
        setModel(previous => ({ ...previous, snapshot: null }));
      }
      await refreshHistory(epoch);
    } catch (error) {
      if (valid(epoch)) setModel(previous => ({ ...previous, historyError: error, historyLoading: false }));
    }
  }
  function reload() {
    if (!snapshot) return;
    void run(async epoch => {
      const next = await getSession(snapshot.session_id);
      if (valid(epoch)) adopt(next);
    }, 'history');
  }
  function recallQuestion(event) {
    if (event.nativeEvent.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || view.loading) return;
    if (event.currentTarget.selectionStart !== event.currentTarget.selectionEnd) return;
    const next = navigateQuestionHistory({ key: event.key, text: input,
      messages: snapshot?.messages, scope: `${owner}:${snapshot?.session_id || ''}`, state: questionHistory.current });
    if (!next) return;
    event.preventDefault();
    questionHistory.current = next.state;
    setDraft({ owner, text: next.text });
  }
  if (authLoading) return <p role="status">Đang kiểm tra phiên đăng nhập...</p>;
  if (!owner) return <p>Vui lòng <Link to="/login" className="text-blue-600 underline">đăng nhập</Link> để bắt đầu hội thoại.</p>;

  const messages = snapshot?.messages || [];

  return <div className="desk-research-workbench"><section aria-label="Hội thoại nghiên cứu" className="research-chat flex min-w-0 min-h-0 flex-1 flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
    <div className="research-context shrink-0 border-b border-slate-100 px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-amber-800">{modeLabel(snapshot)}</p>
        {messages.length > 0 && <div className="flex items-center gap-2" aria-label="Xuất đoạn chat">
          {[['pdf', 'PDF'], ['xlsx', 'Excel']].map(([format, label]) => <button key={format} type="button" disabled={exporting}
            onClick={() => downloadChat(format)}
            className="rounded-md border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50">
            Xuất {label}</button>)}
        </div>}
      </div>
      {exportError && <p role="alert" className="mt-1 text-xs text-red-700">{exportError}</p>}
      {chips.length === 0 && <p className="mt-1 whitespace-pre-wrap break-words text-sm text-slate-600">{cleanContextBanner(snapshot?.context)}</p>}
      {chips.length > 0 && <details className="mt-1 text-xs text-slate-600">
      <summary className="cursor-pointer break-words py-1">Phạm vi: {chips.map(chip => chip.value).join(' · ')}</summary>
      <ul aria-label="Phạm vi đang hỏi" className="mt-1 flex flex-wrap items-center gap-2">
        <li className="text-xs text-slate-500">Đang hỏi về:</li>
        {chips.map(chip => <li key={chip.key} className="rounded-full bg-blue-50 px-2.5 py-1 text-xs text-blue-900">
          <span className="text-blue-700">{chip.label}:</span> {chip.value}
        </li>)}
      </ul></details>}
    </div>
    <div ref={scroll} className="research-chat-log min-h-0 flex-1 space-y-4 overflow-y-auto p-3 sm:p-4" role="log" aria-label="Các lượt hỏi đáp" aria-live="polite">
      {!messages.length && !view.loading && <div className="research-empty">
        <ResearchIcon name="document" /><p className="research-empty-kicker">Không gian nghiên cứu</p>
        <h2>Bắt đầu từ một câu hỏi</h2><p>Tra cứu doanh nghiệp, báo cáo tài chính, báo cáo thường niên, giá cổ phiếu và tin tức trong kho dữ liệu đã kiểm chứng của FinMind.</p>
        <div className="research-examples"><span>Ví dụ câu hỏi</span>{['Giới thiệu tổng quan về FPT', 'Doanh thu thuần FPT năm 2025 là bao nhiêu?', 'Hội đồng quản trị VCB gồm những ai?', 'Tin tức MBB mới nhất'].map(question => <button type="button" key={question} onClick={() => { setDraft({ owner, text: question }); composer.current?.focus(); }}>{question}<ResearchIcon name="send" /></button>)}</div>
      </div>}
      {messages.map((message, index) => {
        const isLast = index === messages.length - 1;
        const choices = clarificationChoices(message.result);
        const suggestions = isLast ? followUps(message.result, choices.length > 0) : [];
        const citations = citationView(message.result);
        const isSelectedSourceTurn = inspectedResult && message.result === inspectedResult;
        return <div
          key={`${index}-${message.timestamp}`}
          ref={isLast ? lastMessageRef : undefined}
          className={`flex ${message.role === "user" ? "justify-end" : "justify-start"}`}
        >
          <div data-status={message.result?.answering?.status || message.result?.status} className={`research-message ${message.role === "user" ? "research-message-user" : "research-message-answer"} min-w-0 max-w-[92%] rounded-xl px-4 py-3 sm:max-w-[85%] ${message.role === "user" ? "bg-blue-600 text-white" : "border border-slate-200 bg-slate-50 text-slate-900"}`}>
            <p className={`research-message-label mb-1 text-xs font-semibold ${message.role === "user" ? "text-blue-100" : "text-blue-700"}`}>
              {message.role === "user" ? "Bạn" : assistantBadgeLabel(message.result)}
            </p>
            {message.role === "user"
              ? <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">{message.content}</p>
              : <ChatMarkdown content={message.content} onCiteClick={citations.length > 0 ? (num => inspectSources(index, num)) : undefined} />}
            {outcomeNotice(message.result) && <p className="mt-2 rounded-lg bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-900">{outcomeNotice(message.result)}</p>}
            {suggestions.length > 0 && <div className="mt-3 flex flex-wrap gap-2" aria-label="Gợi ý tiếp theo">
              {suggestions.map(item => <button key={item.id} type="button"
                disabled={view.loading}
                onClick={() => item.id === 'source' ? inspectSources(index) : submitText(item.reply)}
                className="min-h-10 rounded-full border border-blue-200 bg-white px-3 py-1 text-xs font-medium text-blue-800 hover:bg-blue-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-500 disabled:opacity-50">{item.label}</button>)}
            </div>}
            {choices.length > 0 && <div className="mt-3 grid gap-2 sm:grid-cols-2" aria-label="Lựa chọn làm rõ câu hỏi">
              {choices.map(option => <button key={option.id} type="button"
                disabled={view.loading || !isLast}
                onClick={() => submitText(option.reply)}
                className="min-h-11 rounded-lg border border-blue-200 bg-white px-3 py-2 text-left text-sm text-blue-900 hover:bg-blue-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-500 disabled:cursor-default disabled:opacity-50">
                <span className="block font-medium">{/^\d+$/.test(option.id) ? `${option.id}. ${option.label}` : option.label}</span>
                {option.description && <span className="mt-1 block text-xs text-slate-600">{option.description}</span>}
              </button>)}
            </div>}
            {citations.length > 0 && <button type="button" data-active={isSelectedSourceTurn ? "true" : undefined} className="desk-source-trigger" onClick={() => inspectSources(index)} aria-label={`Xem ${citations.length} nguồn của câu trả lời`}><ResearchIcon name="document" /><span>{citations.length} nguồn tham khảo</span><span>{isSelectedSourceTurn ? "Đang xem nguồn" : "Xem nguồn"}</span><ResearchIcon name="chevron" /></button>}
          </div>
        </div>;
      })}
      {pending !== null && <div className="flex justify-end">
        <div className="research-message research-message-user min-w-0 max-w-[92%] rounded-xl bg-blue-600 px-4 py-3 text-white sm:max-w-[85%]">
          <p className="research-message-label mb-1 text-xs font-semibold text-blue-100">Bạn</p>
          <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">{pending}</p>
        </div>
      </div>}
      {view.loading && <ChatActivity kind={view.loadingKind} />}
      {view.stopped && <p role="status" className="p-3 text-sm text-slate-600">Đã dừng yêu cầu. Bạn có thể sửa câu hỏi hoặc gửi câu khác.</p>}
      {view.error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
        <p>{view.error.message}</p>
        {view.error.status === 401 && <Link to="/login" className="underline">Đăng nhập lại</Link>}
        {snapshot && <button type="button" disabled={view.loading} onClick={reload} className="mt-2 min-h-11 underline disabled:opacity-50">Tải lại phiên</button>}
      </div>}
    </div>
    <form onSubmit={submit} className="research-chat-composer min-w-0 shrink-0 border-t border-slate-200 p-3 sm:p-4">
      <label htmlFor="research-chat-input" className="mb-1 block text-xs font-semibold text-slate-600">Câu hỏi</label>
      <div className="flex gap-2">
        <textarea ref={composer} rows={1} id="research-chat-input" maxLength={4000} value={input} onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); if (input.trim() && !view.loading) void submitText(input); return; }
            if (questionHistory.current || !input.includes('\n')) recallQuestion(event);
          }}
          onChange={event => { questionHistory.current = null; setDraft({ owner, text: event.target.value }); }}
          aria-describedby="question-history-hint"
          disabled={view.loading} placeholder="Nhập câu hỏi về doanh nghiệp, báo cáo tài chính, giá cổ phiếu hoặc tin tức..." autoComplete="off"
          className="h-11 min-w-0 flex-1 rounded-lg border border-slate-200 px-3 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 disabled:bg-slate-100" />
        {view.loading && view.loadingKind === 'chat'
          ? <button key="stop" type="button" onClick={stopQuestion} aria-label="Dừng trả lời" className="h-11 rounded-lg bg-slate-800 px-4 text-sm font-semibold text-white hover:bg-slate-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-500"><ResearchIcon name="stop" /> Dừng</button>
          : <button key="send" type="submit" disabled={view.loading || !input.trim()} className="h-11 rounded-lg bg-blue-600 px-4 text-sm font-semibold text-white hover:bg-blue-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-500 disabled:opacity-40">Gửi <ResearchIcon name="send" /></button>}
      </div>
      <p id="question-history-hint" className="mt-1 text-xs text-slate-500">Enter để gửi · Shift + Enter xuống dòng · ↑ Gọi lại câu hỏi trước</p>
      <p role="note" className="mt-1.5 text-center text-xs font-medium text-slate-500">
        Chỉ hỗ trợ nghiên cứu · Không phải khuyến nghị đầu tư. Vui lòng đối chiếu nguồn gốc trước khi ra quyết định.
      </p>
    </form>
    <Drawer open={historyOpen} title="Lịch sử hội thoại" onClose={onHistoryClose}>
      <div className="space-y-3">
        {view.historyLoading && <p role="status" className="text-sm text-slate-600">Đang tải lịch sử...</p>}
        {view.historyError && <p role="alert" className="text-sm text-red-700">{view.historyError.message}</p>}
        <button type="button" disabled={view.loading || view.historyLoading} onClick={() => void refreshHistory(generation.current)} className="min-h-10 text-sm text-blue-600 underline disabled:opacity-50">Tải lại lịch sử</button>
        <p className="text-xs text-slate-500">Ghim được lưu riêng theo tài khoản trên trình duyệt này.</p>
        {pinView.error && <p role="alert" className="text-xs text-red-700">{pinView.error}</p>}
        {!view.history.length && !view.historyLoading && <p className="text-sm text-slate-600">Chưa có hội thoại nào.</p>}
        {sortPinnedHistory(view.history, pinView.ids).map(item => {
          const isCurrent = snapshot?.session_id === item.session_id;
          return <article key={item.session_id} aria-current={isCurrent ? "true" : undefined} className={`rounded-lg border p-3 desk-history-card ${isCurrent ? "border-blue-400 bg-blue-50/50" : "border-slate-200"}`}>
            <div className="desk-history-heading">
              <p className="break-words font-medium text-slate-900">{item.preview || "Phiên chưa có câu hỏi"}</p>
              <button type="button" className="desk-history-pin" aria-pressed={pinView.ids.includes(item.session_id)} aria-label={`${pinView.ids.includes(item.session_id) ? 'Bỏ ghim' : 'Ghim'} hội thoại ${item.preview || ''}`} onClick={() => togglePin(item.session_id)}>
                <ResearchIcon name="pin" />{pinView.ids.includes(item.session_id) ? 'Đã ghim' : 'Ghim'}
              </button>
            </div>
            <p className="mt-1 text-xs text-slate-500">{isCurrent ? "Đang mở · " : ""}{item.turns} lượt · {formatSavedAt(item.saved_at)}</p>
            <button type="button" disabled={view.loading || isCurrent} onClick={() => resume(item.session_id)} className="mt-2 min-h-10 text-sm text-blue-600 underline disabled:opacity-50">{isCurrent ? "Đang xem phiên này" : "Mở và tiếp tục"}</button>
            <button type="button" disabled={view.historyLoading} onClick={() => void remove(item)} aria-label={`Xóa hội thoại ${item.preview || "chưa có câu hỏi"}`} className="ml-4 mt-2 min-h-10 text-sm text-red-700 underline disabled:opacity-50">Xóa</button>
          </article>;
        })}
      </div>
    </Drawer>
  </section>
    <aside ref={evidenceAsideRef} className="desk-evidence-panel" aria-label="Nguồn của câu trả lời đang xem"><EvidencePanel result={inspectedResult} question={inspectedQuestion} highlightedCitation={highlightedCitation} /></aside>
    <div className="desk-mobile-evidence"><Drawer open={sourcesOpen} title="Nguồn tham khảo" onClose={() => setSourcesOpen(false)}><EvidencePanel result={inspectedResult} question={inspectedQuestion} highlightedCitation={highlightedCitation} /></Drawer></div>
  </div>;
}
