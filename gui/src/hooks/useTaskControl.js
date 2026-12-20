import { useCallback, useEffect, useState } from 'react';
import { tauriApi } from '../lib/tauriApi';
import { isActiveRunStatus } from './useRunStateStream';

export function useTaskControl({
  runStateStore,
  prevRunStatusRef,
  persistConfigNow,
  setConfig,
  setRuntime,
  setSession,
  setAutoRestoreCookie,
  setCourseSyncNotice,
  setSaveStatus,
  setView,
  setActiveTab,
  mountedRef,
  sessionEpochRef,
}) {
  const [starting, setStarting] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [cancellingShutdown, setCancellingShutdown] = useState(false);
  const [cancelShutdownError, setCancelShutdownError] = useState('');
  const [loggingOut, setLoggingOut] = useState(false);
  const [restartingBackend, setRestartingBackend] = useState(false);
  const [startError, setStartError] = useState('');

  useEffect(() => {
    return runStateStore.subscribe(() => {
      const nextState = runStateStore.getSnapshot();
      const nextStatus = nextState?.status || 'idle';
      if (nextState?.shutdown?.state !== 'scheduled' && !nextState?.shutdownOnComplete) {
        setCancelShutdownError('');
      }
      if (!isActiveRunStatus(nextStatus)) {
        setStopping(false);
      }
    });
  }, [runStateStore]);

  const handleStartStudy = useCallback(async () => {
    setStartError('');
    setStarting(true);
    try {
      const ok = await persistConfigNow();
      if (!ok) {
        setStartError('配置保存失败，已取消启动');
        return;
      }
      const nextState = await tauriApi.startAutovisor();
      runStateStore.applyPayload(nextState);
      prevRunStatusRef.current = nextState?.status || 'running';
      setActiveTab('progress');
    } catch (err) {
      setStartError(err?.message || String(err) || '启动 Autovisor GUI 失败');
    } finally {
      setStarting(false);
    }
  }, [persistConfigNow, runStateStore, prevRunStatusRef, setActiveTab]);

  const handleStop = useCallback(async () => {
    setStopping(true);
    try {
      const nextState = await tauriApi.stopAutovisor();
      runStateStore.applyPayload(nextState);
      prevRunStatusRef.current = nextState?.status || 'cancelled';
    } catch (err) {
      setStartError(err?.message || String(err) || '停止任务失败');
    } finally {
      setStopping(false);
    }
  }, [runStateStore, prevRunStatusRef]);

  const handleCancelShutdown = useCallback(async () => {
    if (cancellingShutdown) return;
    setCancellingShutdown(true);
    setCancelShutdownError('');
    try {
      const nextState = await tauriApi.cancelShutdown();
      if (nextState) {
        runStateStore.applyPayload(nextState);
        prevRunStatusRef.current = nextState.status || prevRunStatusRef.current;
      }
    } catch (err) {
      setCancelShutdownError(
        err?.message || String(err) || '取消关机失败，可在命令提示符运行 shutdown /a 手动取消'
      );
    } finally {
      setCancellingShutdown(false);
    }
  }, [cancellingShutdown, runStateStore, prevRunStatusRef]);

  const handleRunCourseCheck = useCallback(
    async (url) => {
      setStartError('');
      try {
        await persistConfigNow();
        const nextState = await tauriApi.runDiagnostic('check_course', url);
        runStateStore.applyPayload(nextState);
        prevRunStatusRef.current = nextState?.status || 'running';
        setActiveTab('progress');
      } catch (err) {
        setStartError(err?.message || String(err) || '启动课程检查失败');
      }
    },
    [persistConfigNow, runStateStore, prevRunStatusRef, setActiveTab]
  );

  const handleCheckBrowser = useCallback(async () => {
    setStartError('');
    try {
      await persistConfigNow();
      const nextState = await tauriApi.runDiagnostic('check_browser', '');
      runStateStore.applyPayload(nextState);
      prevRunStatusRef.current = nextState?.status || 'running';
      setActiveTab('progress');
    } catch (err) {
      setStartError(err?.message || String(err) || '启动浏览器检测失败');
    }
  }, [persistConfigNow, runStateStore, prevRunStatusRef, setActiveTab]);

  const handleRestartBackend = useCallback(async () => {
    if (restartingBackend) return;
    setRestartingBackend(true);
    setStartError('');
    try {
      const rt = await tauriApi.restartBackend();
      setRuntime(rt);
    } catch (err) {
      setStartError(err?.message || String(err) || '重启内置学习引擎失败');
      const rt = await tauriApi.getRuntimeInfo().catch(() => null);
      if (rt) setRuntime(rt);
    } finally {
      setRestartingBackend(false);
    }
  }, [restartingBackend, setRuntime]);

  const handleLogout = useCallback(async () => {
    if (loggingOut) return;
    if (sessionEpochRef) sessionEpochRef.current += 1;
    setLoggingOut(true);
    setStartError('');
    try {
      await persistConfigNow();
      if (mountedRef?.current === false) return;
      if (isActiveRunStatus(runStateStore.getSnapshot()?.status)) {
        const stopped = await tauriApi.stopAutovisor();
        if (mountedRef?.current === false) return;
        runStateStore.applyPayload(stopped);
        prevRunStatusRef.current = stopped?.status || 'idle';
      }
      const rt = await tauriApi.logoutZhs();
      if (mountedRef?.current === false) return;
      if (sessionEpochRef) sessionEpochRef.current += 1;
      setRuntime(rt);
      setSession(null);
      setAutoRestoreCookie(false);
      setCourseSyncNotice?.(null);
      setSaveStatus(null);
      setView('login');
    } catch (err) {
      if (mountedRef?.current === false) return;
      setStartError(err?.message || String(err) || '退出登录失败');
    } finally {
      if (mountedRef?.current !== false) {
        setLoggingOut(false);
      }
    }
  }, [
    loggingOut,
    mountedRef,
    sessionEpochRef,
    persistConfigNow,
    runStateStore,
    prevRunStatusRef,
    setRuntime,
    setSession,
    setAutoRestoreCookie,
    setCourseSyncNotice,
    setSaveStatus,
    setView,
  ]);

  const handleChangeCloseBehavior = useCallback(
    async (behavior) => {
      const rt = await tauriApi.setCloseBehavior(behavior);
      if (rt) setRuntime(rt);
      return rt;
    },
    [setRuntime]
  );

  const handleToggleDebugLog = useCallback(
    (enabled) => {
      const next = Boolean(enabled);
      setConfig((prev) =>
        prev.enableDebugLog === next ? prev : { ...prev, enableDebugLog: next }
      );
      void tauriApi.setDebugLog(next).catch(() => {});
    },
    [setConfig]
  );

  return {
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
  };
}
