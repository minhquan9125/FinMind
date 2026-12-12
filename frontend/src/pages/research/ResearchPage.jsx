import { useEffect, useState } from "react";
import { useSearchParams } from "../../app/router.jsx";
import { Button } from "../../shared/ui/index.js";
import DeskHeader from "../../shared/ui/DeskHeader.jsx";
import UserShell from "../../shared/ui/UserShell.jsx";
import ResearchIcon from "./ResearchIcon.jsx";
import ResearchChat from "./ResearchChat.jsx";
import "./researchLayout.css";

export default function ResearchPage() {
  const [params, setParams] = useSearchParams();
  const [resetKey, setResetKey] = useState(0);
  const [historyCount, setHistoryCount] = useState(0);
  const [busy, setBusy] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(() => params.get("history") === "1");
  useEffect(() => { if (params.get("history") === "1") setHistoryOpen(true); }, [params]);
  function closeHistory() {
    setHistoryOpen(false);
    setParams(previous => { const next = new URLSearchParams(previous); next.delete("history"); return next; }, { replace: true });
  }
  function newResearch() {
    setHistoryOpen(false);
    setParams(previous => {
      const next = new URLSearchParams(previous);
      for (const key of ["question", "company", "period", "autosubmit", "history", "mode"]) next.delete(key);
      return next;
    }, { replace: true });
    setResetKey(value => value + 1);
  }
  return (
    <UserShell activeId="copilot" className="fm-research research-page overflow-hidden"
      contentClassName="research-page-main flex flex-col overflow-hidden">
      <DeskHeader title="Trợ lý nghiên cứu" section="Nghiên cứu" description="Tra cứu doanh nghiệp có nguồn">
        <Button variant="secondary" size="sm" onClick={() => setHistoryOpen(true)} className="gap-1.5 whitespace-nowrap"><ResearchIcon name="history" />Lịch sử ({historyCount})</Button>
        <Button size="sm" aria-label="Nghiên cứu mới" onClick={newResearch} className="gap-1 whitespace-nowrap"><ResearchIcon name="plus" /><span>Nghiên cứu mới</span></Button>
      </DeskHeader>
      <main className="research-canvas research-canvas-chat flex min-h-0 min-w-0 flex-1 flex-col">
        <div className="research-content mx-auto flex min-h-0 w-full flex-1 flex-col">
          <ResearchChat historyOpen={historyOpen} onHistoryClose={closeHistory} resetKey={resetKey} onHistoryCount={setHistoryCount} onBusyChange={setBusy} />
        </div>
      </main>
    </UserShell>
  );
}
