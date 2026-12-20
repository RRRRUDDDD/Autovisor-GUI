import { useCallback, useEffect, useState } from 'react';
import { tauriApi } from '../../lib/tauriApi';

export function usePlaybackWindowControl({ running, isWindows }) {
  const [windowState, setWindowState] = useState(() => ({
    available: false,
    supported: isWindows,
    hidden: false,
    foreground: false,
  }));
  const [windowBusy, setWindowBusy] = useState(false);
  const [windowError, setWindowError] = useState('');

  const windowSupported = isWindows && windowState.supported !== false;

  useEffect(() => {
    if (!running || !isWindows) {
      setWindowState({
        available: false,
        supported: isWindows,
        hidden: false,
        foreground: false,
      });
      setWindowError('');
      return undefined;
    }
    let cancelled = false;
    const poll = async () => {
      try {
        const state = await tauriApi.browserWindow('status');
        if (!cancelled && state) {
          setWindowState({
            available: Boolean(state.available),
            supported: state.supported !== false,
            hidden: Boolean(state.hidden),
            foreground: Boolean(state.foreground),
          });
        }
      } catch {
        /* 窗口状态轮询失败不影响主流程 */
      }
    };
    void poll();
    const timer = setInterval(poll, 3000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [running, isWindows]);

  const togglePlaybackWindow = useCallback(async () => {
    if (windowBusy || !windowSupported || !windowState.available) return;
    setWindowBusy(true);
    setWindowError('');
    try {
      const state = await tauriApi.browserWindow(windowState.hidden ? 'show' : 'hide');
      if (state) {
        setWindowState({
          available: Boolean(state.available),
          supported: state.supported !== false,
          hidden: Boolean(state.hidden),
          foreground: Boolean(state.foreground),
        });
        if (state.ok === false) {
          setWindowError(state.error || '切换播放窗口失败，请重试');
        }
      }
    } catch (err) {
      setWindowError(err?.message || String(err) || '切换播放窗口失败，请重试');
    } finally {
      setWindowBusy(false);
    }
  }, [windowBusy, windowSupported, windowState.available, windowState.hidden]);

  return {
    windowState,
    windowBusy,
    windowError,
    windowSupported,
    togglePlaybackWindow,
  };
}
