import { useCallback, useRef, useState } from 'react';
import { tauriApi } from '../lib/tauriApi';
import { inferBrowserDriver, normalizeConfig } from '../lib/configModel';
import { isActiveRunStatus } from './useRunStateStream';

export function useCourseSync({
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
}) {
  const [refreshingCourses, setRefreshingCourses] = useState(false);
  const [courseSyncNotice, setCourseSyncNotice] = useState(null);
  const loginSeqRef = useRef(0);
  const refreshSeqRef = useRef(0);

  const handleLoginSuccess = useCallback(
    async (result) => {
      const seq = ++loginSeqRef.current;
      const epoch = sessionEpochRef ? ++sessionEpochRef.current : 0;
      const [rt, cfg] = await Promise.all([tauriApi.getRuntimeInfo(), tauriApi.loadConfig()]);
      if (
        mountedRef?.current === false ||
        loginSeqRef.current !== seq ||
        (sessionEpochRef && sessionEpochRef.current !== epoch)
      ) {
        return;
      }
      setRuntime(rt);
      const normalized = applyBackendConfig({
        ...cfg,
        courses: Array.isArray(result?.courses) ? result.courses : cfg?.courses || [],
      });
      setSession(result?.profile || rt?.session || { loggedIn: true, displayName: '智慧树学员' });
      setSaveStatus(null);
      setStartError('');
      setCourseSyncNotice(
        normalized.courses.length > 0
          ? { type: 'success', message: `已自动识别 ${normalized.courses.length} 门课程` }
          : { type: 'info', message: '登录成功，暂未识别到进行中的课程，可点击「刷新课程」重试' }
      );
      setActiveTab('study');
      setView('shell');
    },
    [
      applyBackendConfig,
      mountedRef,
      sessionEpochRef,
      setActiveTab,
      setRuntime,
      setSaveStatus,
      setSession,
      setStartError,
      setView,
    ]
  );

  const handleRefreshCourses = useCallback(async () => {
    const seq = ++refreshSeqRef.current;
    const epoch = sessionEpochRef ? sessionEpochRef.current : 0;
    const isStale = () =>
      mountedRef?.current === false ||
      refreshSeqRef.current !== seq ||
      (sessionEpochRef && sessionEpochRef.current !== epoch);

    setRefreshingCourses(true);
    setCourseSyncNotice(null);
    setStartError('');
    try {
      await persistConfigNow();
      if (isStale()) return;
      const res = await tauriApi.refreshCourses();
      if (isStale()) return;
      const [rt, cfg] = await Promise.all([tauriApi.getRuntimeInfo(), tauriApi.loadConfig()]);
      if (isStale()) return;
      setRuntime(rt);
      const normalized = applyBackendConfig({
        ...cfg,
        courses: Array.isArray(res?.courses) ? res.courses : cfg?.courses || [],
      });
      if (res?.profile) setSession(res.profile);
      setCourseSyncNotice(
        normalized.courses.length > 0
          ? {
              type: 'success',
              message: `课程队列已同步，共识别到 ${normalized.courses.length} 门课程`,
            }
          : {
              type: 'info',
              message: '已完成同步，暂未识别到进行中的课程，可重试或手动补充课程链接',
            }
      );
    } catch (err) {
      if (isStale()) return;
      const msg = err?.message || String(err) || '刷新课程失败';
      setCourseSyncNotice({ type: 'error', message: msg });
    } finally {
      if (mountedRef?.current !== false && refreshSeqRef.current === seq) {
        setRefreshingCourses(false);
      }
    }
  }, [
    applyBackendConfig,
    mountedRef,
    persistConfigNow,
    sessionEpochRef,
    setRuntime,
    setSession,
    setStartError,
  ]);

  const handleSelectBrowser = useCallback(
    (browser) => {
      if (!browser) return;
      setConfig((prev) => ({
        ...prev,
        driver: browser.driver || prev.driver,
        exePath: browser.exePath || '',
      }));
    },
    [setConfig]
  );

  const handleRedetectBrowsers = useCallback(async () => {
    try {
      const rt = await tauriApi.getRuntimeInfo({ refreshBrowsers: true });
      setRuntime(rt);
      const first = rt?.detectedBrowsers?.[0];
      if (first) {
        setConfig((prev) => ({
          ...prev,
          driver: first.driver,
          exePath: first.exePath,
        }));
      }
    } catch {
      // ignore
    }
  }, [setConfig, setRuntime]);

  const handlePickBrowserExe = useCallback(async () => {
    try {
      const picked = await tauriApi.pickBrowserExe();
      if (picked) {
        const inferredDriver = inferBrowserDriver(picked);
        setConfig((prev) => ({ ...prev, driver: inferredDriver, exePath: picked }));
      }
    } catch {
      // 用户取消选择
    }
  }, [setConfig]);

  const handleSaveProxy = useCallback(
    async (nextProxy) => {
      const normalized = normalizeConfig({ ...latestConfigRef.current, proxy: nextProxy });
      latestConfigRef.current = normalized;
      setConfig(normalized);
      await persistConfigNow();
    },
    [latestConfigRef, setConfig, persistConfigNow]
  );

  const handleImportCookies = useCallback(async () => {
    try {
      const picked = await tauriApi.pickCookieFile();
      if (!picked) return;
      cookieImportAttemptRef.current += 1;
      if (view === 'login') {
        setAutoRestoreCookie(true);
        setCookieImportState((prev) => ({ ...prev, importing: true, error: '' }));
      }
      const nextState = await tauriApi.runDiagnostic('import_cookies', picked);
      runStateStore.applyPayload(nextState);
      prevRunStatusRef.current = nextState?.status || 'idle';
      if (view !== 'login') {
        setActiveTab('progress');
      } else if (nextState?.status && !isActiveRunStatus(nextState.status)) {
        const rt = await tauriApi.getRuntimeInfo().catch(() => null);
        if (rt) setRuntime(rt);
        finalizeCookieImport(nextState);
      }
    } catch (err) {
      const msg = err?.message || String(err) || '导入 Cookie 失败';
      if (view === 'login') {
        setCookieImportState((prev) => ({ ...prev, importing: false, error: msg }));
      } else {
        setStartError(msg);
      }
    }
  }, [
    view,
    runStateStore,
    prevRunStatusRef,
    cookieImportAttemptRef,
    setAutoRestoreCookie,
    setCookieImportState,
    setActiveTab,
    setRuntime,
    setStartError,
    finalizeCookieImport,
  ]);

  const handleClearSavedLogin = useCallback(
    async (mode = '') => {
      const rt = await tauriApi.clearSavedLogin(mode);
      if (rt) setRuntime(rt);
      return rt;
    },
    [setRuntime]
  );

  const handleClearCookies = useCallback(async () => {
    try {
      const rt = await tauriApi.clearCookies();
      setRuntime(rt);
      setSession(null);
      setAutoRestoreCookie(false);
      setView('login');
    } catch (err) {
      setStartError(err?.message || String(err) || '清除 Cookie 失败');
    }
  }, [setAutoRestoreCookie, setRuntime, setSession, setStartError, setView]);

  return {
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
  };
}
