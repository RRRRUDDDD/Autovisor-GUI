import { useState, useEffect, useRef, useCallback } from 'react';
import { useQrLogin } from './useQrLogin';
import { useLoginFormState } from './useLoginFormState';
import { resolveActiveBrowser } from './loginValidation';
import { tauriApi } from '../../lib/tauriApi';
import { isValidProxyUrl } from '../../lib/configModel';

export const LOGIN_TAB_IDS = ['phone', 'student', 'qrcode'];

export function useLoginController({
  runtime,
  config,
  autoRestoreCookie = true,
  cookieImportState = null,
  onLoginSuccess,
  onSaveProxy,
  onClearSavedLogin,
}) {
  const [error, setError] = useState('');
  const clearError = useCallback(() => setError(''), []);

  const {
    initialMode,
    resetValidation,
    clearPasswordForMode,
    clearModeFields,
    validateAndBuildCredentials,
    phoneFormBaseProps,
    studentFormBaseProps,
  } = useLoginFormState({ runtime, config, error, clearError });

  const [mode, setMode] = useState(initialMode);
  const [clearingSaved, setClearingSaved] = useState(false);
  const [proxyInput, setProxyInput] = useState(() => config?.proxy || '');
  const [showProxyInput, setShowProxyInput] = useState(() => Boolean(config?.proxy));
  const [loading, setLoading] = useState(false);
  const [restoringCookie, setRestoringCookie] = useState(false);
  const [statusInfo, setStatusInfo] = useState(null);
  const [isOnline, setIsOnline] = useState(() =>
    typeof navigator !== 'undefined' ? navigator.onLine !== false : true
  );

  const autoAttemptedRef = useRef(false);
  const lastImportNonceRef = useRef(cookieImportState?.nonce || 0);
  const mountedRef = useRef(true);
  const modeRef = useRef(mode);
  modeRef.current = mode;

  const proxyInputRef = useRef(null);
  const tabButtonRefs = useRef({});

  const proxyValid = isValidProxyUrl(proxyInput);
  const effectiveProxy = proxyValid ? proxyInput.trim() : '';
  const importingCookies = Boolean(cookieImportState?.importing);
  const detectedBrowsers = runtime?.detectedBrowsers || [];
  const activeBrowser = resolveActiveBrowser(detectedBrowsers, config);

  useEffect(() => {
    const cfgProxy = config?.proxy || '';
    setProxyInput(cfgProxy);
    if (cfgProxy) setShowProxyInput(true);
  }, [config?.proxy]);

  useEffect(() => {
    if (cookieImportState?.error) {
      setError(cookieImportState.error);
    }
  }, [cookieImportState?.error]);

  useEffect(() => {
    const handleOnline = () => setIsOnline(true);
    const handleOffline = () => setIsOnline(false);
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, []);

  useEffect(() => {
    let unlisten = () => {};
    let active = true;
    tauriApi
      .listenLoginStatus((payload) => {
        if (active && payload) {
          setStatusInfo(payload);
        }
      })
      .then((fn) => {
        if (active) unlisten = fn;
        else fn();
      })
      .catch(() => {});
    return () => {
      active = false;
      unlisten();
    };
  }, []);

  const runLogin = useCallback(
    async (request, { isAutoRestore = false } = {}) => {
      setError('');
      setStatusInfo(null);
      setLoading(true);
      if (isAutoRestore) setRestoringCookie(true);
      try {
        const res = await tauriApi.zhsLogin(request);
        if (!mountedRef.current) return;
        if (!request?.rememberCredentials) {
          clearPasswordForMode(request?.mode);
        }
        await onLoginSuccess(res);
      } catch (err) {
        if (!mountedRef.current) return;
        const msg = err?.message || String(err) || '登录失败，请重试';
        if (msg.includes('已取消')) {
          return;
        }
        if (isAutoRestore) {
          if (msg.includes('失效') || msg.includes('过期') || msg.includes('Cookie')) {
            setError('已保存的登录凭证已过期或失效，请重新登录');
          } else {
            setError(`自动恢复登录失败：${msg}`);
          }
        } else {
          setError(msg);
        }
      } finally {
        if (mountedRef.current) {
          setLoading(false);
          setRestoringCookie(false);
          setStatusInfo(null);
        }
      }
    },
    [onLoginSuccess, clearPasswordForMode]
  );

  const {
    qrState,
    startInAppQrLogin,
    cancelActiveQrSession,
    resetQrState,
    handleSaveQrPng,
  } = useQrLogin({
    mode,
    modeRef,
    mountedRef,
    restoringCookie,
    loading,
    effectiveProxy,
    browserExe: activeBrowser?.exePath || config?.exePath || '',
    onClearError: clearError,
    onConfirmed: runLogin,
  });

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      cancelActiveQrSession();
    };
  }, [cancelActiveQrSession]);

  useEffect(() => {
    const nextNonce = cookieImportState?.nonce || 0;
    if (nextNonce > lastImportNonceRef.current) {
      lastImportNonceRef.current = nextNonce;
      autoAttemptedRef.current = false;
    }
    if (
      autoAttemptedRef.current ||
      importingCookies ||
      !autoRestoreCookie ||
      !runtime?.cookieExists
    ) {
      return;
    }
    autoAttemptedRef.current = true;
    void runLogin(
      {
        mode: 'cookie',
        browserExe: activeBrowser?.exePath || config?.exePath || '',
        proxy: effectiveProxy,
      },
      { isAutoRestore: true }
    );
  }, [
    cookieImportState?.nonce,
    importingCookies,
    autoRestoreCookie,
    runtime?.cookieExists,
    activeBrowser?.exePath,
    config?.exePath,
    effectiveProxy,
    runLogin,
  ]);

  const switchMode = useCallback(
    (nextMode) => {
      modeRef.current = nextMode;
      if (mode === 'qrcode' && nextMode !== 'qrcode') {
        cancelActiveQrSession();
        resetQrState();
      }
      setMode(nextMode);
      setError('');
      resetValidation();
    },
    [mode, cancelActiveQrSession, resetQrState, resetValidation]
  );

  const handleTabKeyDown = useCallback(
    (e, idx) => {
      let nextIdx = -1;
      if (e.key === 'ArrowRight') nextIdx = (idx + 1) % LOGIN_TAB_IDS.length;
      else if (e.key === 'ArrowLeft')
        nextIdx = (idx - 1 + LOGIN_TAB_IDS.length) % LOGIN_TAB_IDS.length;
      else if (e.key === 'Home') nextIdx = 0;
      else if (e.key === 'End') nextIdx = LOGIN_TAB_IDS.length - 1;
      if (nextIdx >= 0) {
        e.preventDefault();
        const targetId = LOGIN_TAB_IDS[nextIdx];
        switchMode(targetId);
        tabButtonRefs.current[targetId]?.focus();
      }
    },
    [switchMode]
  );

  const handleBrowserQrFallback = useCallback(async () => {
    cancelActiveQrSession();
    resetQrState();
    const trimmedProxy = proxyInput.trim();
    if (trimmedProxy !== (config?.proxy || '').trim()) {
      await onSaveProxy?.(trimmedProxy);
    }
    await runLogin({
      mode: 'qrcode',
      username: '',
      schoolId: '',
      schoolName: '',
      studentId: '',
      password: '',
      browserExe: activeBrowser?.exePath || config?.exePath || '',
      proxy: trimmedProxy,
      rememberCredentials: false,
    });
  }, [
    cancelActiveQrSession,
    resetQrState,
    proxyInput,
    config?.proxy,
    config?.exePath,
    onSaveProxy,
    runLogin,
    activeBrowser?.exePath,
  ]);

  const handleSubmit = useCallback(
    async (e) => {
      e.preventDefault();
      if (loading || importingCookies) return;

      if (!proxyValid) {
        setShowProxyInput(true);
        setError('代理格式无效，请以 http://、https:// 或 socks5:// 开头');
        setTimeout(() => proxyInputRef.current?.focus(), 0);
        return;
      }

      if (!activeBrowser) {
        setError('未检测到可用浏览器，请先安装或手动选择 Edge / Chrome');
        return;
      }

      const credentials = validateAndBuildCredentials(mode);
      if (!credentials) return;

      const trimmedProxy = proxyInput.trim();
      if (trimmedProxy !== (config?.proxy || '').trim()) {
        await onSaveProxy?.(trimmedProxy);
      }

      await runLogin({
        mode,
        ...credentials,
        browserExe: activeBrowser?.exePath || config?.exePath || '',
        proxy: trimmedProxy,
      });
    },
    [
      loading,
      importingCookies,
      proxyValid,
      activeBrowser,
      mode,
      validateAndBuildCredentials,
      proxyInput,
      config?.proxy,
      config?.exePath,
      onSaveProxy,
      runLogin,
    ]
  );

  const handleClearRemembered = useCallback(
    async (targetMode) => {
      if (clearingSaved || loading) return;
      setClearingSaved(true);
      try {
        if (onClearSavedLogin) {
          await onClearSavedLogin(targetMode);
        } else {
          await tauriApi.clearSavedLogin(targetMode);
        }
        if (!mountedRef.current) return;
        clearModeFields(targetMode);
      } catch (err) {
        if (mountedRef.current) {
          setError(err?.message || String(err) || '清除已记住的账号密码失败');
        }
      } finally {
        if (mountedRef.current) setClearingSaved(false);
      }
    },
    [clearingSaved, loading, onClearSavedLogin, clearModeFields]
  );

  const handleCancelLogin = useCallback(async () => {
    try {
      await tauriApi.cancelZhsLogin();
    } catch {
      // ignore
    }
  }, []);

  const toggleProxyInput = useCallback(() => setShowProxyInput((v) => !v), []);

  const handleChangeProxy = useCallback(
    (val) => {
      setProxyInput(val);
      if (error) setError('');
    },
    [error]
  );

  const backendFailed = runtime?.backendPhase === 'failed';

  return {
    mode,
    loading,
    restoringCookie,
    statusInfo,
    error,
    isOnline,
    backendFailed,
    importingCookies,
    detectedBrowsers,
    activeBrowser,
    proxyInput,
    proxyValid,
    showProxyInput,
    proxyInputRef,
    tabButtonRefs,
    switchMode,
    handleTabKeyDown,
    handleSubmit,
    handleCancelLogin,
    toggleProxyInput,
    handleChangeProxy,
    phoneFormProps: {
      ...phoneFormBaseProps,
      loading,
      clearingSaved,
      onClearRemembered: () => void handleClearRemembered('phone'),
    },
    studentFormProps: {
      ...studentFormBaseProps,
      effectiveProxy,
      loading,
      clearingSaved,
      mountedRef,
      onClearRemembered: () => void handleClearRemembered('student'),
    },
    qrPanelProps: {
      qrState,
      loading,
      importingCookies,
      activeBrowser,
      proxyValid,
      onStartQr: () => void startInAppQrLogin(),
      onSaveQrPng: () => void handleSaveQrPng(),
      onBrowserFallback: () => void handleBrowserQrFallback(),
    },
  };
}
