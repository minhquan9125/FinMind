import AppIcon from "../../shared/ui/AppIcon.jsx";
import { safeSourceUrl } from "../research/citationView.js";
import { useEffect, useRef, useState } from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
  useAuth,
} from "../../app/router.jsx";
import {
  Button,
  Card,
  EmptyState,
  ErrorState,
  Select,
  Sidebar,
  Skeleton,
  Stat,
  StatusBadge,
} from "../../shared/ui/index.js";
import { userMenu } from "../../shared/navigation.js";
import { getCompanyDetail } from "./detailApi.js";
import { addRevealed, recordCompanyVisit } from "./visibleCompanies.js";
import { FACTS, formatFact, toPeriodCode, verification } from "./financials.js";
import {
  followCompany,
  getWatchlist,
  unfollowCompany,
} from "../watchlist/api.js";
import { staleFirst } from "../../shared/api/responseCache.js";
import {
  getSavedNews,
  refreshLivePrice,
  refreshCompanyNews,
} from "./marketDataApi.js";
import { loadCompanyNews } from "./companyData.js";
import { startPricePolling } from "./pricePolling.js";
import PriceHistory from "./PriceHistory.jsx";
import PriceAnalysis from "./PriceAnalysis.jsx";
import CompanyFinancialSummary from "./CompanyFinancialSummary.jsx";
import NewsList from "../../shared/ui/NewsList.jsx";
import CompanyLogo from "../../shared/ui/CompanyLogo.jsx";

const menuPaths = {
  dashboard: "/dashboard",
  companies: "/companies",
  copilot: "/research",
  watchlist: "/watchlist",
  graph: "/graph",
};

const tabs = [
  { id: "overview", label: "Tổng quan" },
  { id: "news", label: "Tin tức" },
  { id: "finance", label: "Tài chính" },
  { id: "reports", label: "Báo cáo & nguồn" },
];

const FACT_GROUPS = [
  {
    title: "Kết quả kinh doanh",
    keys: ["revenue", "revenueYoy", "netProfit", "roe", "roa"],
  },
  {
    title: "Bảng cân đối kế toán",
    keys: ["totalAssets", "liabilities", "equity"],
  },
];
const KEY_FINANCIAL_FACTS = new Set(["revenue", "netProfit", "roe", "totalAssets", "equity"]);
const SIGNED_FINANCIAL_FACTS = new Set(["revenueYoy", "netProfit", "roe", "roa"]);

function factNumericValue(entry) {
  if (!entry || entry.value == null || !Number.isFinite(Number(entry.value))) return null;
  return Number(entry.value);
}

function factValueClass(key, entry) {
  const n = factNumericValue(entry);
  if (n === null) return "text-slate-400";
  if (n < 0) return "text-rose-700";
  if (SIGNED_FINANCIAL_FACTS.has(key) && n > 0 && key !== "roa") return "text-emerald-700";
  if (key === "roa" && n > 0) return "text-emerald-700";
  return "text-slate-900";
}
const localTime = (value) =>
  value
    ? new Date(value).toLocaleString("vi-VN", { timeZone: "Asia/Ho_Chi_Minh" })
    : "Chưa rõ";

export default function CompanyDetailPage() {
  const navigate = useNavigate();
  const { user, userProfile, logout } = useAuth();
  const userId = user?.id;
  const canManageData =
    user?.roles?.some((role) =>
      ["DATA_ENGINEER", "ADMINISTRATOR"].includes(role),
    ) ?? false;
  const { ticker: routeTicker } = useParams();
  const [params, setParams] = useSearchParams();
  const ticker = (routeTicker || "").toUpperCase();
  const currentTicker = useRef(ticker);
  currentTicker.current = ticker;
  const [company, setCompany] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [retryCount, setRetryCount] = useState(0);
  const [activeTab, setActiveTab] = useState(() =>
    tabs.some((tab) => tab.id === params.get("tab"))
      ? params.get("tab")
      : "overview",
  );
  const [period, setPeriod] = useState(toPeriodCode(params.get("period")));
  const [followed, setFollowed] = useState(false);
  const [followError, setFollowError] = useState(null);
  const [marketData, setMarketData] = useState(null);
  const [marketLoading, setMarketLoading] = useState(true);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [marketError, setMarketError] = useState(null);
  const [marketCheckedAt, setMarketCheckedAt] = useState(null);
  const [newsData, setNewsData] = useState(null);
  const [newsLoading, setNewsLoading] = useState(true);
  const [newsError, setNewsError] = useState(null);
  const [dataRetryCount, setDataRetryCount] = useState(0);
  const [newsRetryCount, setNewsRetryCount] = useState(0);
  const [refreshingPrice, setRefreshingPrice] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setCompany(null);
    staleFirst(`companies/${ticker}`, () => getCompanyDetail(ticker), (data) => {
      if (cancelled) return;
      if (data) {
        addRevealed(userId, data.id);
        recordCompanyVisit(userId, data);
      }
      setCompany(data);
      setLoading(false);
    })
      .catch((caught) => {
        if (!cancelled) setError(caught.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [ticker, retryCount, userId]);

  useEffect(() => {
    setMarketLoading(true);
    setHistoryLoading(false);
    setMarketError(null);
    setMarketData(null);
    setMarketCheckedAt(null);
  }, [ticker]);

  useEffect(() => {
    if (activeTab !== "overview" || loading || error || company?.id !== ticker)
      return;
    return startPricePolling({
      symbol: ticker,
      onResult: setMarketData,
      onError: setMarketError,
      onChecked: (stamp) => {
        setMarketCheckedAt(stamp);
        setMarketError(null);
      },
      onSettled: () => setMarketLoading(false),
      onHistoryLoading: setHistoryLoading,
      canPrepare: true,
    });
  }, [
    ticker,
    activeTab,
    dataRetryCount,
    loading,
    error,
    company,
    canManageData,
  ]);

  async function refreshPrices() {
    if (refreshingPrice || !canManageData) return;
    const requestedTicker = ticker;
    setRefreshingPrice(true);
    setNewsRetryCount((count) => count + 1);
    try {
      await refreshLivePrice(requestedTicker);
      if (currentTicker.current === requestedTicker)
        setDataRetryCount((count) => count + 1);
    } catch (caught) {
      if (currentTicker.current === requestedTicker)
        setMarketError(caught.message);
    } finally {
      setRefreshingPrice(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    setNewsLoading(true);
    setNewsError(null);
    setNewsData(null);
    loadCompanyNews({
      symbol: ticker,
      signal: controller.signal,
      api: {
        read: getSavedNews,
        refresh: canManageData ? refreshCompanyNews : null,
      },
      onResult: setNewsData,
      onError: setNewsError,
      onSettled: () => setNewsLoading(false),
    });

    return () => controller.abort();
  }, [ticker, newsRetryCount, canManageData]);

  // Kỳ trên URL không có dữ liệu thì chọn kỳ mới nhất.
  useEffect(() => {
    if (
      company?.periods?.length &&
      !company.periods.some((item) => item.period === period)
    )
      setPeriod(company.periods[0].period);
  }, [company, period]);

  useEffect(() => {
    let cancelled = false;
    setFollowError(null);
    getWatchlist()
      .then((data) => {
        if (!cancelled)
          setFollowed(data.items.some((item) => item.ticker === ticker));
      })
      .catch(() => {
        if (!cancelled) setFollowed(false);
      });
    return () => {
      cancelled = true;
    };
  }, [ticker]);

  function toggleFollow() {
    const next = !followed;
    setFollowed(next);
    setFollowError(null);
    (next ? followCompany : unfollowCompany)(ticker).catch((caught) => {
      setFollowed(!next);
      setFollowError(caught.message);
    });
  }

  useEffect(() => {
    setActiveTab(
      tabs.some((tab) => tab.id === params.get("tab"))
        ? params.get("tab")
        : "overview",
    );
    const nextPeriod = toPeriodCode(params.get("period"));
    if (nextPeriod) setPeriod(nextPeriod);
  }, [params]);
  function selectTab(tab) {
    setActiveTab(tab);
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.set("tab", tab);
        return next;
      },
      { replace: true },
    );
  }

  const selectedFinancial = company?.periods?.find(
    (item) => item.period === period,
  );
  const periodOptions = (company?.periods || []).map((item) => ({
    value: item.period,
    label: item.label,
  }));
  const periodStatus = verification(selectedFinancial?.status);
  const visibleCompanySources = (company?.sources || []).filter(
    (source) => typeof source === "string" && source.trim() && !/entrade/i.test(source),
  );
  const graphAvailable = Boolean(company);

  const newsContent = (
    <Card
      title={`Tin tức gần đây · ${ticker}`}
      description="Tin từ nguồn FireAnt · Ngày đăng và liên kết nguồn hiển thị trên từng bài"
    >
      {newsLoading && (
        <p role="status" className="mb-3 text-xs text-slate-500">
          Đang kiểm tra tin mới…
        </p>
      )}
      {newsError && newsData?.articles?.length > 0 && (
        <p role="status" className="mb-3 text-xs text-amber-700">
          {newsError}
        </p>
      )}
      {newsLoading && !newsData ? (
        <Skeleton rows={3} />
      ) : newsError && !newsData?.articles?.length ? (
        <ErrorState
          message={newsError}
          onRetry={() => setNewsRetryCount((count) => count + 1)}
        />
      ) : newsData?.articles.length ? (
        <NewsList articles={newsData.articles} descriptions />
      ) : (
        <EmptyState title={`Chưa có tin FireAnt đã lưu cho ${ticker}`} />
      )}
    </Card>
  );

  return (
    <div className="fm-workspace fm-company-detail flex min-h-screen bg-[#F8FAFC] text-[#0F172A]">
      <Sidebar
        groups={userMenu}
        activeId="companies"
        onSelect={(id) => navigate(menuPaths[id])}
        profile={userProfile}
        onProfile={() => navigate("/profile")}
        onLogout={logout}
      />
      <main className="min-w-0 flex-1">
        <header className="flex min-h-16 flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-white px-4 py-3 sm:px-6 lg:px-8">
          <nav
            aria-label="Đường dẫn"
            className="flex items-center gap-2 text-xs text-slate-500"
          >
            <Link to="/dashboard" className="hover:text-blue-600">
              Tổng quan
            </Link>
            <span>/</span>
            <Link to="/companies" className="hover:text-blue-600">
              Doanh nghiệp
            </Link>
            <span>/</span>
            <span className="font-semibold text-slate-900">{ticker}</span>
          </nav>
          <div className="flex flex-wrap items-center gap-2">
            {canManageData && (
              <Button
                variant="secondary"
                className="!min-h-8 !px-3 !py-1 !text-xs"
                disabled={refreshingPrice}
                onClick={refreshPrices}
              >
                {refreshingPrice ? "Đang lấy giá…" : "Làm mới giá/tin"}
              </Button>
            )}
          </div>
        </header>

        <div className="mx-auto w-full max-w-[1240px] space-y-6 px-4 py-6 sm:px-6 lg:px-8">
          {loading ? (
            <Skeleton rows={8} />
          ) : error ? (
            <ErrorState
              message={error}
              onRetry={() => setRetryCount((count) => count + 1)}
            />
          ) : !company ? (
            <EmptyState
              title="Mã chứng khoán không hợp lệ"
              description="Nhập mã cổ phiếu gồm 3 chữ cái, ví dụ CTR."
              action={
                <Link
                  className="text-sm font-semibold text-blue-600"
                  to="/companies"
                >
                  Xem danh mục doanh nghiệp →
                </Link>
              }
            />
          ) : (
            <>
              <Card className="desk-company-banner">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <div className="approved-company-identity">
                      <CompanyLogo
                        ticker={company.id}
                        name={company.name}
                        logoUrl={company.logoUrl}
                        size="lg"
                        className="approved-company-monogram"
                      />
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <h1 className="text-3xl font-bold tracking-tight">
                            {company.id}
                          </h1>
                          <StatusBadge tone="info">
                            Mã: {company.id}
                          </StatusBadge>
                          <StatusBadge tone="neutral">
                            Ngành: {company.sector}
                          </StatusBadge>
                          {company.exchange && (
                            <StatusBadge tone="neutral">
                              Sàn: {company.exchange}
                            </StatusBadge>
                          )}
                        </div>
                        <p className="mt-2 text-sm text-slate-600">
                          {company.name}
                        </p>
                      </div>
                    </div>
                  </div>
                  <div className="flex flex-col items-start gap-2 sm:items-end">
                    <Button variant="secondary" onClick={toggleFollow}>
                      <AppIcon
                        name="watchlist"
                        fill={followed ? "currentColor" : "none"}
                      />
                      {followed ? "Đang theo dõi" : "Theo dõi"}
                    </Button>
                    {followError && (
                      <span role="alert" className="text-[11px] text-rose-700">
                        {followError}
                      </span>
                    )}
                    {graphAvailable && (
                      <Link
                        className="text-sm font-medium text-blue-600 hover:underline"
                        to={`/graph?company=${encodeURIComponent(ticker)}`}
                      >
                        Khám phá quan hệ dữ liệu →
                      </Link>
                    )}
                  </div>
                </div>
              </Card>

              <div className="desk-company-workspace">
                <div
                  role="tablist"
                  aria-label="Thông tin doanh nghiệp"
                  className="flex gap-1 overflow-x-auto border-b border-slate-200"
                >
                  {tabs.map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={activeTab === tab.id}
                      onClick={() => selectTab(tab.id)}
                      className={`whitespace-nowrap border-b-2 px-4 py-3 text-sm font-semibold ${activeTab === tab.id ? "border-blue-600 text-blue-600" : "border-transparent text-slate-500 hover:text-slate-800"}`}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>

                <div className="desk-company-sections grid gap-6 lg:grid-cols-12 lg:items-start">
                  <div className="space-y-5 lg:col-span-8">
                    {activeTab === "overview" && (
                      <>
                        <Card
                          title={`Giá & khối lượng theo ngày · ${ticker}`}
                          description="Nến ngày đã lưu; trong giờ giao dịch có thể thêm nến tạm từ KBS · Giá chưa điều chỉnh theo sự kiện doanh nghiệp"
                          action={
                            <Button
                              variant="secondary"
                              className="!min-h-8 !px-3 !py-1 !text-xs"
                              disabled={
                                marketLoading ||
                                historyLoading ||
                                refreshingPrice
                              }
                              onClick={() =>
                                setDataRetryCount((count) => count + 1)
                              }
                            >
                              {marketLoading || historyLoading
                                ? "Đang tải…"
                                : "Làm mới biểu đồ"}
                            </Button>
                          }
                        >
                          <p className="mb-3 text-xs text-slate-500">
                            Tự kiểm tra khi đang xem · Nguồn cập nhật:{" "}
                            {localTime(marketData?.fetched_at)} · Kiểm tra lần
                            cuối: {localTime(marketCheckedAt)}
                          </p>
                          {historyLoading && (
                            <p
                              role="status"
                              className="mb-3 text-xs text-slate-500"
                            >
                              Đang tải lịch sử khoảng 6 tháng…
                            </p>
                          )}
                          {marketData?.live?.reason &&
                            !/entrade/i.test(marketData.live.reason) && (
                              <p
                                role="status"
                                className={`mb-3 text-xs ${["CLOSED", "BREAK"].includes(marketData.live.session_status) ? "text-slate-500" : marketData.live.stale ? "text-amber-700" : "text-slate-500"}`}
                              >
                                {marketData.live.reason}
                              </p>
                            )}
                          {marketError && marketData && (
                            <p
                              role="status"
                              className="mb-3 text-xs text-amber-700"
                            >
                              {marketError}. Đang giữ biểu đồ đã tải.
                            </p>
                          )}
                          {(marketLoading && !marketData) ||
                          (historyLoading && !marketData?.bars?.length) ? (
                            <Skeleton rows={3} />
                          ) : marketError && !marketData?.bars?.length ? (
                            <ErrorState
                              message={marketError}
                              onRetry={() =>
                                setDataRetryCount((count) => count + 1)
                              }
                            />
                          ) : (
                            <PriceHistory data={marketData} />
                          )}
                        </Card>
                        <Card title="Tổng quan doanh nghiệp">
                          <dl className="grid gap-x-8 gap-y-4 text-sm sm:grid-cols-2">
                            {[
                              ["Tên doanh nghiệp", company.name],
                              ["Mã chứng khoán", company.id],
                              ["Ngành", company.sector],
                              company.exchange ? ["Sàn giao dịch", company.exchange] : null,
                            ]
                              .filter(Boolean)
                              .map(([label, value]) => (
                                <div
                                  key={label}
                                  className="border-b border-slate-100 pb-3"
                                >
                                  <dt className="text-xs text-slate-500">
                                    {label}
                                  </dt>
                                  <dd className="mt-1 font-medium">{value}</dd>
                                </div>
                              ))}
                          </dl>
                        </Card>
                        <div className="grid gap-3 sm:grid-cols-3">
                          <Stat label="Ngành" value={company.sector} />
                          <Stat label="Sàn" value={company.exchange || "—"} />
                          <Stat
                            label="Kỳ BCTC mới nhất"
                            value={company.periods[0]?.label || "Chưa có"}
                          />
                        </div>
                        <Card
                          title={`Phân tích giá & dòng tiền · ${ticker}`}
                          description="Tính từ dữ liệu đã lưu trong cơ sở dữ liệu · Thiếu dữ liệu được ghi rõ, không ước tính"
                        >
                          <PriceAnalysis key={ticker} symbol={ticker} />
                        </Card>
                        {newsContent}
                      </>
                    )}

                    {activeTab === "news" && newsContent}

                    {activeTab === "finance" && (
                      <Card
                        title="Tổng quan tài chính"
                        description="Số liệu BCTC đã lưu trong cơ sở dữ liệu · Thiếu dữ liệu được ghi rõ, không ước tính"
                        action={
                          periodOptions.length > 0 && (
                            <Select
                              label="Kỳ dữ liệu"
                              options={periodOptions}
                              value={period}
                              onChange={(event) =>
                                setPeriod(event.target.value)
                              }
                            />
                          )
                        }
                      >
                        {selectedFinancial ? (
                          <>
                            <CompanyFinancialSummary
                              company={company}
                              selected={selectedFinancial}
                            />
                            <div
                              className={`mb-4 rounded-xl border px-3.5 py-2.5 text-xs ${
                                selectedFinancial.status === "MISMATCH"
                                  ? "border-rose-300 bg-rose-50 text-rose-950"
                                  : selectedFinancial.status === "PARTIAL"
                                    ? "border-amber-300 bg-amber-50/90 text-amber-950"
                                    : selectedFinancial.status === "VERIFIED"
                                      ? "border-emerald-200 bg-emerald-50/70 text-emerald-950"
                                      : "border-slate-200 bg-slate-50 text-slate-700"
                              }`}
                            >
                              <div className="flex flex-wrap items-center gap-2">
                                <StatusBadge tone={periodStatus.tone}>
                                  {periodStatus.label}
                                </StatusBadge>
                                <span className="font-medium">
                                  Kỳ: {selectedFinancial.label}
                                  {selectedFinancial.endDate
                                    ? ` · Kết thúc ${new Date(selectedFinancial.endDate).toLocaleDateString("vi-VN")}`
                                    : ""}
                                  {selectedFinancial.publishedAt
                                    ? ` · Công bố ${new Date(selectedFinancial.publishedAt).toLocaleDateString("vi-VN")}`
                                    : ""}
                                  {visibleCompanySources.length
                                    ? ` · Nguồn số liệu: ${visibleCompanySources.join(", ")}`
                                    : ""}
                                </span>
                              </div>
                              {selectedFinancial.status === "MISMATCH" && (
                                <p className="mt-1.5 text-[11px] text-rose-900">
                                  ⚠ Lưu ý đối chiếu: Số liệu tự lập/tổng hợp kỳ này có thể chênh lệch so với báo cáo sau soát xét hoặc kiểm toán.
                                </p>
                              )}
                              {selectedFinancial.status === "PARTIAL" && (
                                <p className="mt-1.5 text-[11px] text-amber-900">
                                  ⚠ Lưu ý đối chiếu: Một phần chỉ tiêu kỳ này lấy từ nguồn dữ liệu tổng hợp, mới đối chiếu một phần với báo cáo kiểm toán (PDF).
                                </p>
                              )}
                              {!["VERIFIED", "PARTIAL", "MISMATCH"].includes(selectedFinancial.status) && (
                                <p className="mt-1.5 text-[11px] text-slate-600">
                                  Số liệu kỳ này ghi nhận từ báo cáo định kỳ đã công bố, chưa có bản đối chiếu kiểm toán.
                                </p>
                              )}
                            </div>
                            <div className="grid gap-4 lg:grid-cols-2">
                              {FACT_GROUPS.map((group) => {
                                const visibleKeys = group.keys.filter(
                                  (key) => factNumericValue(selectedFinancial.facts[key]) !== null,
                                );
                                if (!visibleKeys.length) return null;
                                return (
                                <section
                                  key={group.title}
                                  className="overflow-hidden rounded-xl border border-slate-200 bg-white"
                                >
                                  <h3 className="border-b border-slate-200 bg-slate-50 px-4 py-2.5 text-xs font-semibold uppercase tracking-wide text-slate-600">
                                    {group.title}
                                  </h3>
                                  <dl className="divide-y divide-slate-100">
                                    {visibleKeys.map((key) => {
                                      const fact = FACTS.find(
                                        (item) => item.key === key,
                                      );
                                      const entry = selectedFinancial.facts[key];
                                      const numeric = factNumericValue(entry);
                                      const isKeyMetric = KEY_FINANCIAL_FACTS.has(key);
                                      const rowStatus = entry?.status;
                                      const state = verification(rowStatus);
                                      const isRatioSource = key === "roe" || key === "roa";
                                      const isGrowth = fact.kind === "growth";
                                      const rowBg =
                                        rowStatus === "MISMATCH"
                                          ? "bg-rose-50/70 border-l-4 border-l-rose-500"
                                          : numeric !== null && numeric < 0
                                            ? "bg-rose-50/35 border-l-4 border-l-rose-400"
                                            : isKeyMetric
                                              ? "bg-slate-50/50 border-l-4 border-l-blue-500"
                                              : "border-l-4 border-l-transparent";

                                      return (
                                        <div
                                          key={key}
                                          className={`flex items-center justify-between gap-4 px-4 py-3 ${rowBg}`}
                                        >
                                          <dt className="min-w-0 text-sm text-slate-700">
                                            <span className={isKeyMetric ? "font-semibold text-slate-900" : "font-medium"}>
                                              {fact.label}
                                            </span>
                                            <span className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px]">
                                              {isRatioSource ? (
                                                <span className="text-slate-500">Chỉ số sinh lời từ nguồn dữ liệu</span>
                                              ) : isGrowth ? (
                                                <span className="text-slate-500">So với cùng kỳ năm trước</span>
                                              ) : rowStatus === "MISMATCH" ? (
                                                <span className="rounded bg-rose-100 px-1.5 py-0.5 font-semibold text-rose-800">
                                                  ⚠ {state.label}
                                                </span>
                                              ) : rowStatus === "PARTIAL" ? (
                                                <span className="rounded bg-amber-100/90 px-1.5 py-0.5 font-medium text-amber-900">
                                                  {state.label}
                                                </span>
                                              ) : rowStatus === "VERIFIED" ? (
                                                <span className="rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-700">
                                                  ✓ {state.label}
                                                </span>
                                              ) : null}
                                            </span>
                                          </dt>
                                          <dd className="shrink-0 text-right tabular-nums">
                                            {isGrowth ? (
                                              <span
                                                className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-sm font-bold ${
                                                  numeric > 0
                                                    ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                                                    : numeric < 0
                                                      ? "border-rose-200 bg-rose-50 text-rose-700"
                                                      : "border-slate-200 bg-slate-50 text-slate-700"
                                                }`}
                                              >
                                                {numeric > 0 && <span aria-hidden="true" className="text-[10px]">▲</span>}
                                                {numeric < 0 && <span aria-hidden="true" className="text-[10px]">▼</span>}
                                                {formatFact(entry, fact.kind)}
                                              </span>
                                            ) : (
                                              <span className={`text-base font-bold ${factValueClass(key, entry)}`}>
                                                {formatFact(entry, fact.kind)}
                                              </span>
                                            )}
                                          </dd>
                                        </div>
                                      );
                                    })}
                                  </dl>
                                </section>
                                );
                              })}
                            </div>
                            {selectedFinancial.status === "MISMATCH" && (
                              <p
                                role="note"
                                className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800"
                              >
                                Số liệu kỳ này có thể lệch so với báo cáo kiểm
                                toán/soát xét (do điều chỉnh sau kiểm toán hoặc
                                khác thời điểm tổng hợp). Hãy tham khảo tài liệu
                                ở tab “Báo cáo &amp; nguồn” khi cần đối chiếu
                                chi tiết.
                              </p>
                            )}
                          </>
                        ) : (
                          <EmptyState
                            title={`Chưa có số liệu BCTC cho ${company.id}`}
                            description="Mã này chưa được thu thập báo cáo tài chính vào hệ thống."
                          />
                        )}
                      </Card>
                    )}

                    {activeTab === "reports" && (
                      <Card
                        title="Báo cáo & nguồn công bố"
                        description="Tài liệu BCTC công bố / kiểm toán (PDF) dùng để đối chiếu số liệu"
                      >
                        {company.reports.length === 0 && (
                          <EmptyState title="Chưa có tài liệu BCTC đối chiếu đã lưu cho mã này" />
                        )}
                        <div className="space-y-3">
                          {company.reports.map((report) => {
                            const state = verification(report.status);
                            return (
                              <article
                                key={report.id}
                                className="rounded-lg border border-slate-200 bg-slate-50 p-4"
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <h3 className="text-sm font-semibold">
                                    {report.title || "Báo cáo tài chính"}
                                  </h3>
                                  <StatusBadge tone={state.tone}>
                                    {state.label}
                                  </StatusBadge>
                                </div>
                                <p className="mt-2 text-xs text-slate-500">
                                  Kỳ:{" "}
                                  {company.periods.find(
                                    (item) => item.period === report.period,
                                  )?.label || report.period}
                                </p>
                                {safeSourceUrl(report.url) ? (
                                  <a
                                    className="mt-2 inline-block text-xs font-medium text-blue-600 hover:underline"
                                    href={safeSourceUrl(report.url)}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                  >
                                    Mở tài liệu gốc →
                                  </a>
                                ) : (
                                  <p className="mt-1 text-xs text-slate-500">
                                    Chưa có liên kết tài liệu gốc
                                  </p>
                                )}
                              </article>
                            );
                          })}
                        </div>
                      </Card>
                    )}
                  </div>

                  <aside className="lg:col-span-4 space-y-5">
                    <Card
                      className="approved-company-quickdata"
                      title="Dữ liệu doanh nghiệp"
                    >
                      <dl>
                        <div>
                          <dt>Mã / Sàn</dt>
                          <dd>
                            {ticker} · {company.exchange || "—"}
                          </dd>
                        </div>
                        <div>
                          <dt>Ngành</dt>
                          <dd>{company.sector}</dd>
                        </div>
                        <div>
                          <dt>Kỳ báo cáo</dt>
                          <dd className="flex flex-wrap items-center justify-end gap-1.5">
                            <span>{selectedFinancial?.label || "Chưa có"}</span>
                            {selectedFinancial && selectedFinancial.status !== "VERIFIED" && (
                              <StatusBadge tone={periodStatus.tone}>
                                {periodStatus.label}
                              </StatusBadge>
                            )}
                          </dd>
                        </div>
                        {["revenue", "netProfit", "roe", "roa"]
                          .filter((key) => factNumericValue(selectedFinancial?.facts?.[key]) !== null)
                          .map((key) => {
                            const fact = FACTS.find((item) => item.key === key);
                            const entry = selectedFinancial?.facts?.[key];
                            return (
                              <div key={key}>
                                <dt className="font-medium text-slate-700">
                                  {key === "revenue"
                                    ? "Doanh thu / TNHĐ"
                                    : fact.label}
                                </dt>
                                <dd className={`tabular-nums ${factValueClass(key, entry)}`}>
                                  {formatFact(entry, fact.kind)}
                                </dd>
                              </div>
                            );
                          })}
                      </dl>
                      <p>
                        Kiểm tra kỳ báo cáo, đơn vị và nguồn trước khi sử dụng
                        số liệu.
                      </p>
                    </Card>

                    <Card
                      title={`Hỏi FinMind về ${ticker}`}
                      description="Tiếp tục nghiên cứu doanh nghiệp trong Trợ lý nghiên cứu"
                    >
                      <div className="space-y-3 text-sm">
                        <Link
                          className="block rounded-lg border border-slate-200 p-3 text-blue-600 hover:bg-blue-50"
                          to={`/research?company=${ticker}${period ? `&period=${encodeURIComponent(period)}` : ""}&question=${encodeURIComponent(`Doanh thu ${ticker}${selectedFinancial ? ` ${selectedFinancial.label}` : ""} thay đổi như thế nào?`)}`}
                        >
                          Doanh thu {ticker} {selectedFinancial?.label} thay đổi như thế nào? →
                        </Link>
                        <Link
                          className="block rounded-lg border border-slate-200 p-3 text-blue-600 hover:bg-blue-50"
                          to={`/research?company=${ticker}`}
                        >
                          Đặt câu hỏi khác →
                        </Link>
                      </div>
                    </Card>
                  </aside>
                </div>
              </div>
            </>
          )}
          <footer className="border-t border-slate-200 pb-8 pt-3 text-center text-xs text-slate-500">
            Chỉ hỗ trợ mục đích nghiên cứu · Không phải khuyến nghị đầu tư
          </footer>
        </div>
      </main>
    </div>
  );
}
