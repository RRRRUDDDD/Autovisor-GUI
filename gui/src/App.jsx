import { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import LoginView from './components/LoginView';
import WorkspaceView from './components/WorkspaceView';
import SettingsView from './components/SettingsView';
import ProgressView from './components/ProgressView';
import CloseChoiceDialog from './components/CloseChoiceDialog';
import { ScheduledShutdownBanner } from './components/ShutdownBanner';
import {
  APP_NAV_ITEMS,
  AppNavRail,
  AppStatusBanners,
  AppTopHeader,
} from './components/AppShellChrome';
import { tauriApi } from './lib/tauriApi';
import { useTheme } from './lib/theme';
import { RunStateContext } from './lib/runStateStore';
import { clearPreReviewLimit } from './lib/reviewLimitStore';
import { useAutoSaveConfig } from './hooks/useAutoSaveConfig';
import { isActiveRunStatus, useRunStateStream } from './hooks/useRunStateStream';
import { useUpdateChecker } from './hooks/useUpdateChecker';
import { useCourseSync } from './hooks/useCourseSync';
import { useTaskControl } from './hooks/useTaskControl';

// Stable pass-through wrappers that look up `tauriApi` methods dynamically at call time.
const IPC_ACTIONS = {
  openPath: (target) => tauriApi.openPath(target),
  openUrl: (url) => tauriApi.openUrl(url),
  listLogFiles: () => tauriApi.listLogFiles(),
  readLogFile: (path) => tauriApi.readLogFile(path),
  testNotification: (payload) => tauriApi.testNotification(payload),
  testLlmConnection: (payload) => tauriApi.testLlmConnection(payload),
  fetchLlmModels: (payload) => tauriApi.fetchLlmModels(payload),
  testQuestionBank: (payload) => tauriApi.testQuestionBank(payload),
  exportQuestionCache: () => tauriApi.exportQuestionCache(),
  importQuestionCache: () => tauriApi.importQuestionCache(),
  clearQuestionCache: () => tauriApi.clearQuestionCache(),
};

export default function App() {
  const { isDark, toggleLightDark } = useTheme();
  const [view, setView] = useState('login'); // 'login' | 'shell'
  const [activeTab, setActiveTab] = useState('study'); // 'study' | 'progress' | 'settings'
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [runtime, setRuntime] = useState(null);
  const [session, setSession] = useState(null);
  const [autoRestoreCookie, setAutoRestoreCookie] = useState(true);

  const mountedRef = useRef(true);
  const preReviewLimitRef = useRef(null);
  const courseSyncNoticeSetterRef = useRef(null);
  const loadSeqRef = useRef(0);
  const sessionEpochRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const {
    config,
    setConfig,
    latestConfigRef,
    saving,
    setSaveStatus,
    dirty,
    visibleSaveStatus,
    configValidForSave,
    setSettingsFieldsValid,
    applyBackendConfig: applyBackendConfigRaw,
    persistConfigNow,
    handleRetrySave,
  } = useAutoSaveConfig({ mountedRef });

  const applyBackendConfig = useCallback(
    (nextConfig) => {
      const normalized = applyBackendConfigRaw(nextConfig);
      if (normalized.quizOnlyMode || !normalized.reviewMode) {
        clearPreReviewLimit(preReviewLimitRef);
      }
      return normalized;
    },
    [applyBackendConfigRaw]
  );

  const {
    runStateStore,
    taskRunning,
    hasRunHistory,
    shutdownScheduled,
    shutdownInfo,
    prevRunStatusRef,
    cookieImportState,
    setCookieImportState,
    cookieImportAttemptRef,
    finalizeCookieImport,
  } = useRunStateStream({
    setRuntime,
    setAutoRestoreCookie,
  });

  const clearCourseSyncNotice = useCallback((notice) => {
    courseSyncNoticeSetterRef.current?.(notice);
  }, []);

  const {
    starting,
    stopping,
    cancellingShutdown,
    cancelShutdownError,
    loggingOut,
    restartingBackend,
    startError,
    setStartError,
    handleStartStudy,
    handleStop,
    handleCancelShutdown,
    handleRunCourseCheck,
    handleCheckBrowser,
    handleRestartBackend,
    handleLogout,
    handleChangeCloseBehavior,
    handleToggleDebugLog,
  } = useTaskControl({
    runStateStore,
    prevRunStatusRef,
    persistConfigNow,
    setConfig,
    setRuntime,
    setSession,
    setAutoRestoreCookie,
    setCourseSyncNotice: clearCourseSyncNotice,
    setSaveStatus,
    setView,
    setActiveTab,
    mountedRef,
    sessionEpochRef,
  });

  const {
    refreshingCourses,
    courseSyncNotice,
    setCourseSyncNotice,
    handleLoginSuccess,
    handleRefreshCourses,
    handleSelectBrowser,
    handleRedetectBrowsers,
    handlePickBrowserExe,
    handleSaveProxy,
    handleImportCookies,
    handleClearSavedLogin,
    handleClearCookies,
  } = useCourseSync({
    view,
    setView,
    setActiveTab,
    setRuntime,
    setSession,
    setAutoRestoreCookie,
    setConfig,
    latestConfigRef,
    applyBackendConfig,
    persistConfigNow,
    setSaveStatus,
    setStartError,
    runStateStore,
    prevRunStatusRef,
    cookieImportAttemptRef,
    setCookieImportState,
    finalizeCookieImport,
    mountedRef,
    sessionEpochRef,
  });
  courseSyncNoticeSetterRef.current = setCourseSyncNotice;

  const {
    updateInfo,
    checkingUpdate,
    updateError,
    updateDismissed,
    setUpdateDismissed,
    handleManualCheckUpdate,
  } = useUpdateChecker({
    loading,
    backendPhase: runtime?.backendPhase,
    latestConfigRef,
    mountedRef,
  });

  const loadAll = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    setLoading(true);
    setLoadError('');
    try {
      const [rt, cfg, st] = await Promise.all([
        tauriApi.getRuntimeInfo(),
        tauriApi.loadConfig(),
        tauriApi.getRunState(),
      ]);
      if (!mountedRef.current || loadSeqRef.current !== seq) return;
      setRuntime(rt);
      applyBackendConfig(cfg);
      runStateStore.reset(st);
      prevRunStatusRef.current = st?.status || 'idle';
      if (isActiveRunStatus(st?.status)) {
        setSession(rt?.session || { loggedIn: true, displayName: '智慧树学员' });
        setView('shell');
        setActiveTab('progress');
      }
    } catch (err) {
      if (!mountedRef.current || loadSeqRef.current !== seq) return;
      setLoadError(err?.message || String(err) || '初始化配置失败');
    } finally {
      if (mountedRef.current && loadSeqRef.current === seq) {
        setLoading(false);
      }
    }
  }, [applyBackendConfig, runStateStore, prevRunStatusRef]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleReturnToProgress = useCallback(() => setActiveTab('progress'), []);
  const handleBackToStudy = useCallback(() => setActiveTab('study'), []);
  const handleOpenSettings = useCallback(() => setActiveTab('settings'), []);
  const handleDismissUpdate = useCallback(() => setUpdateDismissed(true), [setUpdateDismissed]);

  const currentNav = APP_NAV_ITEMS.find((item) => item.id === activeTab) || APP_NAV_ITEMS[0];
  const userLabel = session?.displayName || session?.account || '已登录学员';
  const userSub =
    session?.schoolName && session.schoolName !== userLabel ? session.schoolName : '';

  let content;
  if (loading) {
    content = (
      <div className="flex min-h-screen flex-col items-center justify-center gap-4 bg-surface">
        <div className="flex h-14 w-14 items-center justify-center rounded-[20px] bg-primary-container text-on-primary-container">
          <Loader2 className="h-7 w-7 animate-spin" aria-hidden="true" />
        </div>
        <p className="text-sm text-on-surface-variant">正在检测本机浏览器与登录环境...</p>
      </div>
    );
  } else if (view === 'login') {
    content = (
      <>
        {shutdownScheduled && (
          <div className="bg-surface px-4 pt-4">
            <div className="mx-auto max-w-5xl">
              <ScheduledShutdownBanner
                shutdownInfo={shutdownInfo}
                cancelling={cancellingShutdown}
                cancelError={cancelShutdownError}
                onCancel={handleCancelShutdown}
                className="mb-0"
              />
            </div>
          </div>
        )}
        <LoginView
          runtime={runtime}
          config={config}
          autoRestoreCookie={autoRestoreCookie}
          cookieImportState={cookieImportState}
          isDark={isDark}
          restartingBackend={restartingBackend}
          onToggleTheme={toggleLightDark}
          onLoginSuccess={handleLoginSuccess}
          onSelectBrowser={handleSelectBrowser}
          onRedetectBrowsers={handleRedetectBrowsers}
          onPickBrowserExe={handlePickBrowserExe}
          onImportCookies={handleImportCookies}
          onSaveProxy={handleSaveProxy}
          onClearSavedLogin={handleClearSavedLogin}
          onRestartBackend={handleRestartBackend}
        />
      </>
    );
  } else {
    content = (
      <div className="m3-app-shell min-h-screen bg-surface text-on-surface pb-16 md:pb-0">
        <AppNavRail
          activeTab={activeTab}
          onSelectTab={setActiveTab}
          taskRunning={taskRunning}
          showSettingsAttention={!configValidForSave || visibleSaveStatus?.type === 'error'}
          isDark={isDark}
          onToggleTheme={toggleLightDark}
          loggingOut={loggingOut}
          onLogout={handleLogout}
        />

        <div className="m3-shell-body">
          <AppTopHeader
            heading={currentNav.heading}
            taskRunning={taskRunning}
            activeTab={activeTab}
            onOpenProgress={handleReturnToProgress}
            userLabel={userLabel}
            userSub={userSub}
            isDark={isDark}
            onToggleTheme={toggleLightDark}
          />

          <main
            className={`flex min-h-0 flex-1 flex-col px-4 pb-4 md:pr-6 md:pl-2 ${
              activeTab === 'study' ? 'md:overflow-hidden' : 'overflow-y-auto overscroll-contain'
            }`}
          >
            <AppStatusBanners
              loadError={loadError}
              onReload={loadAll}
              runtime={runtime}
              restartingBackend={restartingBackend}
              onRestartBackend={handleRestartBackend}
              shutdownScheduled={shutdownScheduled}
              activeTab={activeTab}
              shutdownInfo={shutdownInfo}
              cancellingShutdown={cancellingShutdown}
              cancelShutdownError={cancelShutdownError}
              onCancelShutdown={handleCancelShutdown}
              updateInfo={updateInfo}
              updateDismissed={updateDismissed}
              onDismissUpdate={handleDismissUpdate}
              onOpenUrl={IPC_ACTIONS.openUrl}
            />

            {activeTab === 'study' && (
              <WorkspaceView
                config={config}
                onChangeConfig={setConfig}
                runtime={runtime}
                dirty={dirty}
                saving={saving}
                saveStatus={visibleSaveStatus}
                refreshingCourses={refreshingCourses}
                courseSyncNotice={courseSyncNotice}
                starting={starting}
                startError={startError}
                taskRunning={taskRunning}
                hasRunHistory={hasRunHistory}
                onRefreshCourses={handleRefreshCourses}
                onRetrySave={handleRetrySave}
                onStartStudy={handleStartStudy}
                onReturnToProgress={handleReturnToProgress}
                onCheckCourse={handleRunCourseCheck}
                preReviewLimitRef={preReviewLimitRef}
              />
            )}

            {activeTab === 'progress' && (
              <ProgressView
                config={config}
                runtime={runtime}
                onBack={handleBackToStudy}
                onStop={handleStop}
                onRestart={handleStartStudy}
                onOpenPath={IPC_ACTIONS.openPath}
                onOpenSettings={handleOpenSettings}
                onRelogin={handleLogout}
                onCancelShutdown={handleCancelShutdown}
                onToggleDebugLog={handleToggleDebugLog}
                stopping={stopping}
                cancellingShutdown={cancellingShutdown}
                cancelShutdownError={cancelShutdownError}
              />
            )}

            {activeTab === 'settings' && (
              <SettingsView
                config={config}
                onChangeConfig={setConfig}
                runtime={runtime}
                dirty={dirty}
                saving={saving}
                saveStatus={visibleSaveStatus}
                onRetrySave={handleRetrySave}
                onValidityChange={setSettingsFieldsValid}
                taskRunning={taskRunning}
                onSelectBrowser={handleSelectBrowser}
                onRedetectBrowsers={handleRedetectBrowsers}
                onPickBrowserExe={handlePickBrowserExe}
                onCheckBrowser={handleCheckBrowser}
                onRestartBackend={handleRestartBackend}
                restartingBackend={restartingBackend}
                onTestNotification={IPC_ACTIONS.testNotification}
                onTestLlmConnection={IPC_ACTIONS.testLlmConnection}
                onFetchLlmModels={IPC_ACTIONS.fetchLlmModels}
                onTestQuestionBank={IPC_ACTIONS.testQuestionBank}
                onExportQuestionCache={IPC_ACTIONS.exportQuestionCache}
                onImportQuestionCache={IPC_ACTIONS.importQuestionCache}
                onClearQuestionCache={IPC_ACTIONS.clearQuestionCache}
                onImportCookies={handleImportCookies}
                onClearCookies={handleClearCookies}
                onOpenPath={IPC_ACTIONS.openPath}
                onOpenUrl={IPC_ACTIONS.openUrl}
                onListLogFiles={IPC_ACTIONS.listLogFiles}
                onReadLogFile={IPC_ACTIONS.readLogFile}
                onChangeCloseBehavior={handleChangeCloseBehavior}
                onToggleDebugLog={handleToggleDebugLog}
                onCheckUpdate={handleManualCheckUpdate}
                checkingUpdate={checkingUpdate}
                updateInfo={updateInfo}
                updateError={updateError}
              />
            )}
          </main>
        </div>
      </div>
    );
  }

  return (
    <RunStateContext.Provider value={runStateStore}>
      {content}
      <CloseChoiceDialog onRuntimeUpdated={setRuntime} />
    </RunStateContext.Provider>
  );
}
