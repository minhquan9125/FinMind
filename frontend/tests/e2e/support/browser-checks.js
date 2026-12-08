import { chromium, expect } from '@playwright/test';
import {
  checkExport, mobileCitation, missingCitationLocator, cancelHistoryDeletion, emptyQuestionCannotSubmit,
  deleteHistoryModalChoices, newsCitationInChat, stopRequestAndSendNew, multiClaimDistinctCitations,
  twoTabsIsolatedSessions, newsAndBctnCitationsNotSwapped, keyboardOnlyNavigation, partialAndErrorTextLabels,
  previousTurnSourceCommand, newConversationResetsFptContext, b3VerifiedAndBlockedChatUi,
} from './chat-browser.js';
import { concurrentRefresh } from './refresh-browser.js';
import { profileUsesCurrentSession } from './profile-browser.js';
import {
  companiesCatalogAndSelect, companySwitchToEmptyNoStaleData, companyLoadingDisabledStates,
  companyUnitAndPeriodDisplay, companyFourStatesAndChatError, navigateDashboardChatCitation,
  narrowFormsLoginDashboardChat, errorAlertDesktopAndMobile, responsiveDashboardWatchlist,
  numericFormattingNegativeZeroMissing, refreshAndBackCompanyContext, vcbDetailAndInvalidTicker,
} from './companies-browser.js';
import {
  graphTwoHopsAndSafeUrls, graphEmptyAndErrorNoMock, graphMobileDrawer, graphNewsEdgeEvidence,
} from './graph-browser.js';
import {
  watchlistAddReloadRemove, watchlistUserIsolationAndLinks, watchlistNetworkErrorOnAdd,
} from './watchlist-browser.js';
import {
  chatRefreshOnceNoDuplicate, expiredRefreshRedirectsToLogin, reopenSessionWithExpiredAccess,
} from './auth-browser.js';
import {
  adminEvaluationAndBudgetGuard, adminGeminiKeysMaskedAndDelete, adminCorpusSwitch,
  adminIngestionNewsFlow, adminTracesAuditNoSecret, adminMascotDoesNotObscure,
} from './admin-browser.js';
import {
  adminSourcesRendersConfig, adminSourcesShowsCrawlRuns, adminSourcesEmptyRunsState,
  adminSourcesLinkToSettings, adminSourcesErrorAndRetry, adminSourcesResearcherRedirect,
  adminSourcesGuestRedirect, adminSourcesDataEngineerUiAccess, adminOverviewKpiAndServices,
  adminOverviewAlertsAndActivity, adminOverviewErrorRetry, adminIngestionFilterStatusTabs,
  adminIngestionOpenArticleModalAndApprove, adminIngestionBulkDeleteEmptySelectionGuard,
  adminIngestionSettingsWorkspaceRenders, adminIngestionNewsGraphTabUi,
  adminJobsListAndLaunchValidation, adminCorpusListAndDocumentsFilter,
} from './expanded-admin-ops-browser.js';
import {
  dashboardRendersOverviewAndNews, dashboardEmptyWatchlistAndCopilotLink,
  dashboardApiErrorAndRetry, dashboardWatchlistTickerNavigates, companiesSearchByTicker,
  companiesSearchWithoutDiacritics, companiesFilterBySector, companiesEmptySearchResult,
  companiesPreviewDrawerOpensDetail, companyDetailTabsSwitch, companyDetailNewsTabRenders,
  companyDetailInvalidTickerUi, companyDetailAskFinmindDeepLink, companyDetailToggleFollowButton,
  companyDetailPeriodSelectorChange, uploadPageResearcherRestricted,
  uploadPageDataEngineerRendersPanel, legacySearchPageRendersAndQueries,
  legacySearchPageErrorHandles500, legacyAnalysisPageRendersChunksAndVocab,
} from './expanded-dashboard-companies-browser.js';
import {
  homeLandingRendersHeroAndNav, homeLandingMobileNoOverflow, homeLandingPrimaryCtaNavigates,
  loginEmptyFieldsShowsValidation, loginWrongCredentialsShows401Error,
  loginTogglePasswordVisibility, loginLinksToRegisterAndForgotPassword,
  loginAlreadyAuthRedirectsByRole, registerEmptyAndWeakPasswordValidation,
  registerMismatchAndTermsValidation, registerDuplicateEmail409ShowsError,
  forgotPasswordUnauthSubmitsAndShowsSuccess, resetPasswordMissingTokenShowsAlert,
  resetPasswordMismatchAndSuccessFlow, unknownAndProtectedRoutesFallback,
} from './expanded-home-auth-browser.js';
import {
  graphRendersVersionsAndDefaultCompany, graphSwitchListAndMapViews,
  graphSearchEntityFiltersList, graphRelationDrawerShowsEvidenceAndPage,
  graphBlocksJavascriptUrlInEvidence, graphEmptyNodesShowsGracefulState,
  graphApi500ShowsErrorAndRetry, graphLegendAndControlsVisible,
  graphVersionSwitchUpdatesQuery, graphMobileResponsiveListDefault,
  graphRelationMissingUrlShowsStatusNotice, graphNodeDetailOrResetWorks,
} from './expanded-graph-profile-browser.js';
import {
  chatDeepLinkPrefillsComposer, chatSwitchBetweenSavedSessions,
  chatDeleteHistoryConfirmRemovesSession, chatXssPayloadRenderedSafelyAsText,
  chatDoubleSubmitPreventedWhilePending, chatHttp429RateLimitShowsNotice,
  chatHttp500ServerErrorShowsNotice, chatHttp503UnavailableShowsNotice,
  chatEvidencePanelOpensAndCloses, chatSwitchesBetweenCitations1And2,
  chatNewConversationButtonResetsMessages, chatComposerSupportsEnterOrSubmitButton,
  chatPinHistoryItemPersistsUi, watchlistAddMultipleTickersAndFilter,
  watchlistFilterBySectorSelect, watchlistSearchByKeyword,
  watchlistRemoveError500ShowsAlert, watchlistNoMoreCompaniesToAddModal,
} from './expanded-chat-watchlist-browser.js';
import {
  adminTracesListAndFilters, adminTracesEightCardDetail, adminTracesNotFoundErrorState,
  adminConfigBudgetAndPaidRatesUi, adminConfigLimitsPanelEditAndHistory,
  adminConfigGeminiKeysAddToggleDelete, adminConfigStoreUnusableBanner,
  adminEvaluationQuestionsFilterAndPick, adminEvaluationStartRunAndDetail,
  adminEvaluationRunningInterruptButton, adminEvaluationEvaluatorRoleUiAccess,
  adminUsersListSearchAndDetail, adminUsersSelfLockProtectionUi,
  adminUsersUpdateAccessAndConversations, adminAuditCategoryTabsAndReadOnly,
  profilePageDisplaysAccountAndResetLink, researcherBlockedFromAllAdminRoutesUi,
} from './expanded-admin-config-users-browser.js';

export const origin = 'http://127.0.0.1:5193';
const email = 'qa-user@example.com';
const password = 'QA-fixture-pass!24';

export async function attachScreenshot(page, info, name = 'screenshot') {
  if (!info) return;
  try {
    const body = await page.screenshot({ fullPage: false });
    await info.attach(name, { contentType: 'image/png', body });
  } catch {
    // Playwright captures failure screenshot automatically.
  }
}

export async function seedAuth(page, {
  id = 'qa-owner',
  name = 'QA Owner',
  email: userEmail = 'qa@example.com',
  roles = ['RESEARCHER'],
  token = 'qa-browser-fixture',
  refreshToken = 'qa-refresh-fixture',
  expiresInMs = 300_000,
  extraInit = null,
} = {}) {
  await page.addInitScript(({ id, name, userEmail, roles, token, refreshToken, expiresInMs, extraInit }) => {
    localStorage.setItem('finmind_auth_session', JSON.stringify({
      token,
      refreshToken,
      expiresAtTimestamp: Date.now() + expiresInMs,
      user: { id, name, email: userEmail, roles },
    }));
    if (extraInit && extraInit.chatSession) {
      sessionStorage.setItem('chat_active_' + id, extraInit.chatSession);
    }
  }, { id, name, userEmail, roles, token, refreshToken, expiresInMs, extraInit });
}

export async function isolatedPage(browser, work, handleApi, options = {}) {
  const viewport = options.viewport ?? { width: 1366, height: 768 };
  const context = await browser.newContext({ viewport });
  try {
    await context.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin !== origin) return route.abort('failed');
      if (url.pathname.startsWith('/api/')) {
        return handleApi ? handleApi(route, url) : route.abort('failed');
      }
      return route.continue();
    });
    const page = await context.newPage();
    const result = await work(page, context);
    if (options.info) {
      await attachScreenshot(page, options.info);
    }
    return result;
  } finally {
    await context.close();
  }
}

export const browserChecks = {
  profileUsesCurrentSession,
  emptyQuestionCannotSubmit,
  concurrentRefresh,
  cancelHistoryDeletion,
  mobileCitation,
  missingCitationLocator,
  deleteHistoryModalChoices,
  newsCitationInChat,
  stopRequestAndSendNew,
  multiClaimDistinctCitations,
  twoTabsIsolatedSessions,
  newsAndBctnCitationsNotSwapped,
  keyboardOnlyNavigation,
  partialAndErrorTextLabels,
  previousTurnSourceCommand,
  newConversationResetsFptContext,
  b3VerifiedAndBlockedChatUi,
  crossBrowserChromeAndEdge: async (browser, item, info) => {
    const mockCoreApi = async (route, url) => {
      const p = url.pathname;
      if (p === '/api/companies') return route.fulfill({ json: { items: [{ ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ', exchange: 'HOSE', latestPeriod: '2024-YEAR' }] } });
      if (p === '/api/companies/FPT') return route.fulfill({ json: { ticker: 'FPT', name: 'Công ty Cổ phần FPT', sector: 'Công nghệ', exchange: 'HOSE', periods: [], reports: [], sources: [] } });
      if (p === '/api/watchlist') return route.fulfill({ json: { items: [], companies: [] } });
      if (p.startsWith('/api/market-data/companies/') && p.endsWith('/news')) return route.fulfill({ json: { articles: [], items: [] } });
      if (p.startsWith('/api/market-data/')) return route.fulfill({ json: { articles: [], items: [] } });
      if (p === '/api/research/chat/sessions') return route.fulfill({ json: { items: [] } });
      return route.abort('failed');
    };
    const runCoreFlow = async (targetBrowser, label) => isolatedPage(targetBrowser, async page => {
      await page.goto(origin + '/login');
      await expect(page.getByRole('heading', { name: 'Đăng nhập vào FinMind' })).toBeVisible();
      await seedAuth(page);
      await page.goto(origin + '/dashboard');
      await expect(page.getByRole('heading', { name: 'Tổng quan thị trường' })).toBeVisible();
      await page.goto(origin + '/companies/FPT');
      await expect(page.getByText('Công ty Cổ phần FPT').first()).toBeVisible();
      await page.goto(origin + '/research');
      await expect(page.getByLabel('Câu hỏi', { exact: true })).toBeVisible();
      return label;
    }, mockCoreApi, { info });

    await runCoreFlow(browser, 'Chromium');
    const edge = await chromium.launch({ channel: 'msedge', headless: true });
    try {
      await runCoreFlow(edge, 'Edge');
    } finally {
      await edge.close();
    }
    return 'Chromium + Microsoft Edge (msedge): kiểm luồng chính /login -> /dashboard -> /companies/FPT -> /research hoạt động đồng nhất trên cả hai trình duyệt.';
  },
  companiesCatalogAndSelect,
  companySwitchToEmptyNoStaleData,
  companyLoadingDisabledStates,
  companyUnitAndPeriodDisplay,
  companyFourStatesAndChatError,
  navigateDashboardChatCitation,
  narrowFormsLoginDashboardChat,
  errorAlertDesktopAndMobile,
  responsiveDashboardWatchlist,
  numericFormattingNegativeZeroMissing,
  refreshAndBackCompanyContext,
  vcbDetailAndInvalidTicker,
  graphTwoHopsAndSafeUrls,
  graphEmptyAndErrorNoMock,
  graphMobileDrawer,
  graphNewsEdgeEvidence,
  watchlistAddReloadRemove,
  watchlistUserIsolationAndLinks,
  watchlistNetworkErrorOnAdd,
  chatRefreshOnceNoDuplicate,
  expiredRefreshRedirectsToLogin,
  reopenSessionWithExpiredAccess,
  adminEvaluationAndBudgetGuard,
  adminGeminiKeysMaskedAndDelete,
  adminCorpusSwitch,
  adminIngestionNewsFlow,
  adminTracesAuditNoSecret,
  adminMascotDoesNotObscure,
  // Expanded S1-S6 (100 UI checks)
  adminSourcesRendersConfig,
  adminSourcesShowsCrawlRuns,
  adminSourcesEmptyRunsState,
  adminSourcesLinkToSettings,
  adminSourcesErrorAndRetry,
  adminSourcesResearcherRedirect,
  adminSourcesGuestRedirect,
  adminSourcesDataEngineerUiAccess,
  dashboardRendersOverviewAndNews,
  dashboardEmptyWatchlistAndCopilotLink,
  dashboardApiErrorAndRetry,
  dashboardWatchlistTickerNavigates,
  companiesSearchByTicker,
  companiesSearchWithoutDiacritics,
  companiesFilterBySector,
  companiesEmptySearchResult,
  companiesPreviewDrawerOpensDetail,
  companyDetailTabsSwitch,
  companyDetailNewsTabRenders,
  companyDetailInvalidTickerUi,
  companyDetailAskFinmindDeepLink,
  companyDetailToggleFollowButton,
  companyDetailPeriodSelectorChange,
  uploadPageResearcherRestricted,
  uploadPageDataEngineerRendersPanel,
  legacySearchPageRendersAndQueries,
  legacySearchPageErrorHandles500,
  legacyAnalysisPageRendersChunksAndVocab,
  homeLandingRendersHeroAndNav,
  homeLandingMobileNoOverflow,
  homeLandingPrimaryCtaNavigates,
  loginEmptyFieldsShowsValidation,
  loginWrongCredentialsShows401Error,
  loginTogglePasswordVisibility,
  loginLinksToRegisterAndForgotPassword,
  loginAlreadyAuthRedirectsByRole,
  registerEmptyAndWeakPasswordValidation,
  registerMismatchAndTermsValidation,
  registerDuplicateEmail409ShowsError,
  forgotPasswordUnauthSubmitsAndShowsSuccess,
  resetPasswordMissingTokenShowsAlert,
  resetPasswordMismatchAndSuccessFlow,
  unknownAndProtectedRoutesFallback,
  graphRendersVersionsAndDefaultCompany,
  graphSwitchListAndMapViews,
  graphSearchEntityFiltersList,
  graphRelationDrawerShowsEvidenceAndPage,
  graphBlocksJavascriptUrlInEvidence,
  graphEmptyNodesShowsGracefulState,
  graphApi500ShowsErrorAndRetry,
  graphLegendAndControlsVisible,
  graphVersionSwitchUpdatesQuery,
  graphMobileResponsiveListDefault,
  graphRelationMissingUrlShowsStatusNotice,
  graphNodeDetailOrResetWorks,
  chatDeepLinkPrefillsComposer,
  chatSwitchBetweenSavedSessions,
  chatDeleteHistoryConfirmRemovesSession,
  chatXssPayloadRenderedSafelyAsText,
  chatDoubleSubmitPreventedWhilePending,
  chatHttp429RateLimitShowsNotice,
  chatHttp500ServerErrorShowsNotice,
  chatHttp503UnavailableShowsNotice,
  chatEvidencePanelOpensAndCloses,
  chatSwitchesBetweenCitations1And2,
  chatNewConversationButtonResetsMessages,
  chatComposerSupportsEnterOrSubmitButton,
  chatPinHistoryItemPersistsUi,
  watchlistAddMultipleTickersAndFilter,
  watchlistFilterBySectorSelect,
  watchlistSearchByKeyword,
  watchlistRemoveError500ShowsAlert,
  watchlistNoMoreCompaniesToAddModal,
  adminOverviewKpiAndServices,
  adminOverviewAlertsAndActivity,
  adminOverviewErrorRetry,
  adminIngestionFilterStatusTabs,
  adminIngestionOpenArticleModalAndApprove,
  adminIngestionBulkDeleteEmptySelectionGuard,
  adminIngestionSettingsWorkspaceRenders,
  adminIngestionNewsGraphTabUi,
  adminJobsListAndLaunchValidation,
  adminCorpusListAndDocumentsFilter,
  adminTracesListAndFilters,
  adminTracesEightCardDetail,
  adminTracesNotFoundErrorState,
  adminConfigBudgetAndPaidRatesUi,
  adminConfigLimitsPanelEditAndHistory,
  adminConfigGeminiKeysAddToggleDelete,
  adminConfigStoreUnusableBanner,
  adminEvaluationQuestionsFilterAndPick,
  adminEvaluationStartRunAndDetail,
  adminEvaluationRunningInterruptButton,
  adminEvaluationEvaluatorRoleUiAccess,
  adminUsersListSearchAndDetail,
  adminUsersSelfLockProtectionUi,
  adminUsersUpdateAccessAndConversations,
  adminAuditCategoryTabsAndReadOnly,
  profilePageDisplaysAccountAndResetLink,
  researcherBlockedFromAllAdminRoutesUi,
  exportPdf: (browser, item, info) => checkExport(browser, 'pdf', info),
  exportExcel: (browser, item, info) => checkExport(browser, 'xlsx', info),
  loginNetwork: (browser, item, info) => isolatedPage(browser, async page => {
    const response = await page.goto(origin + '/login');
    expect(response.status()).toBe(200);
    const loginButton = page.getByRole('button', { name: 'Đăng nhập', exact: true });
    await page.locator('input[type=email]').fill(email);
    await page.locator('input[type=password]').fill(password);
    const failed = page.waitForEvent('requestfailed', {
      predicate: request => new URL(request.url()).pathname === '/api/v1/auth/login',
      timeout: 8_000,
    });
    await loginButton.click();
    await failed;
    await expect(page.getByText(/không thể|kết nối|failed to fetch|lỗi mạng/i).first()).toBeVisible();
    await expect(loginButton).toBeEnabled();
    await expect(page).toHaveURL(/\/login$/);
    const storage = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
    expect(storage).not.toContain(password);
    return 'Chromium 375×812: request đăng nhập lỗi mạng, thông báo hiển thị, nút thử lại khả dụng, URL giữ /login và Web Storage không chứa mật khẩu fixture.';
  }, undefined, { viewport: { width: 375, height: 812 }, info }),
  mobileLogin: (browser, item, info) => isolatedPage(browser, async page => {
    await page.goto(origin + '/login');
    for (const selector of ['input[type=email]', 'input[type=password]']) {
      await expect(page.locator(selector)).toBeVisible();
    }
    await expect(page.getByRole('button', { name: 'Đăng nhập', exact: true })).toBeVisible();
    const sizes = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
    expect(sizes[0]).toBeLessThanOrEqual(sizes[1]);
    return 'Chromium 375×812: form đăng nhập hiển thị hai trường và nút gửi, trang không tràn ngang.';
  }, undefined, { viewport: { width: 375, height: 812 }, info }),
};
