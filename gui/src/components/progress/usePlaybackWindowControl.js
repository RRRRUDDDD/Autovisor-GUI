import { useCallback, useEffect, useRef, useState } from 'react';
import { tauriApi } from '../../lib/tauriApi';

function sameWindowState(a, b) {
  return (
    a.available === b.available &&
    a.supported === b.supported &&
    a.hidden === b.hidden &&
    a.foreground === b.foreground
  );
}

function toWindowState(state, fallbackSupported) {
  return {
    available: Boolean(state.available),
    supported: state.supported !== false && fallbackSupported !== false,
    hidden: Boolean(state.hidden),
    foreground: Boolean(state.foreground),
  };
}

export function usePlaybackWindowControl({ running, isWindows }) {
  const [windowState, setWindowState] = useState(() => ({
    available: false,
    supported: isWindows,
    hidden: false,
    foreground: false,
  }));
  const [windowBusy, setWindowBusy] = useState(false);
  const [windowError, setWindowError] = useState('');

  const mountedRef = useRef(true);
  const opSeqRef = useRef(0);
  const windowStateRef = useRef(windowState);

  const updateWindowStateIfChanged = useCallback((next) => {
    if (sameWindowState(windowStateRef.current, next)) return;
    windowStateRef.current = next;
    setWindowState(next);
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const windowSupported = isWindows && windowState.supported !== false;

  useEffect(() => {
    if (!running || !isWindows) {
      opSeqRef.current += 1;
      const idleState = {
        available: false,
        supported: isWindows,
        hidden: false,
        foreground: false,
      };
      updateWindowStateIfChanged(idleState);
      setWindowError((prev) => (prev ? '' : prev));
      return undefined;
    }

    let cancelled = false;
    let timer = null;

    const scheduleNext = () => {
      if (cancelled || !mountedRef.current) return;
      timer = setTimeout(pollOnce, 3000);
    };

    const pollOnce = async () => {
      const seqAtStart = opSeqRef.current;
      try {
        const state = await tauriApi.browserWindow('status');
        if (!cancelled && mountedRef.current && state && opSeqRef.current === seqAtStart) {
          updateWindowStateIfChanged(toWindowState(state, true));
        }
      } catch {
        /* 窗口状态轮询失败不影响主流程 */
      } finally {
        scheduleNext();
      }
    };

    void pollOnce();
    return () => {
      cancelled = true;
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
    };
  }, [running, isWindows, updateWindowStateIfChanged]);

  const togglePlaybackWindow = useCallback(async () => {
    if (windowBusy || !windowSupported || !windowState.available) return;
    const seq = ++opSeqRef.current;
    setWindowBusy(true);
    setWindowError('');
    try {
      const state = await tauriApi.browserWindow(windowState.hidden ? 'show' : 'hide');
      if (!mountedRef.current || opSeqRef.current !== seq) return;
      if (state) {
        updateWindowStateIfChanged(toWindowState(state, true));
        if (state.ok === false) {
          setWindowError(state.error || '切换播放窗口失败，请重试');
        }
      }
    } catch (err) {
      if (!mountedRef.current || opSeqRef.current !== seq) return;
      setWindowError(err?.message || String(err) || '切换播放窗口失败，请重试');
    } finally {
      if (mountedRef.current && opSeqRef.current === seq) {
        setWindowBusy(false);
      }
    }
  }, [
    windowBusy,
    windowSupported,
    windowState.available,
    windowState.hidden,
    updateWindowStateIfChanged,
  ]);

  return {
    windowState,
    windowBusy,
    windowError,
    windowSupported,
    togglePlaybackWindow,
  };
}
