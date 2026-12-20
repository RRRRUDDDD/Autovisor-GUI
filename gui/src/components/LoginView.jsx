import { useState, useEffect, useRef, useCallback } from 'react';
import {
  GraduationCap,
  LogIn,
  Loader2,
  AlertCircle,
  Smartphone,
  School,
  QrCode,
  Upload,
  Sun,
  Moon,
  Check,
  WifiOff,
  RefreshCw,
} from 'lucide-react';
import Button from './ui/Button';
import PhoneLoginForm from './login/PhoneLoginForm';
import StudentLoginForm from './login/StudentLoginForm';
import QrLoginPanel from './login/QrLoginPanel';
import LoginEnvBar from './login/LoginEnvBar';
import { useQrLogin } from './login/useQrLogin';
import {
  getUnboundSchoolHint,
  resolveActiveBrowser,
  validateLoginPassword,
  validatePhoneAccount,
  validateSchoolName,
  validateStudentId,
} from './login/loginValidation';
import { tauriApi } from '../lib/tauriApi';
import { isValidProxyUrl } from '../lib/configModel';

const LOGIN_TABS = [
  { id: 'phone', label: '手机号登录', icon: Smartphone },
  { id: 'student', label: '学号登录', icon: School },
  { id: 'qrcode', label: '扫码登录', icon: QrCode },
];

const EMPTY_FIELD_ERRORS = {
  username: '',
  phonePassword: '',
  school: '',
  studentId: '',
  studentPassword: '',
};

const LoginView = ({
  runtime,
  config,
  autoRestoreCookie = true,
  cookieImportState = null,
  isDark = false,
  restartingBackend = false,
  onToggleTheme,
  onLoginSuccess,
  onSelectBrowser,
  onRedetectBrowsers,
  onPickBrowserExe,
  onImportCookies,
  onSaveProxy,
  onClearSavedLogin,
  onRestartBackend,
}) => {
  const savedLogin = runtime?.savedLogin || null;
  const savedMode =
    savedLogin?.loginMode || runtime?.session?.loginMode || config?.loginMode || '';
  const initialMode =
    savedMode === 'student'
      ? 'student'
      : savedMode === 'qrcode'
        ? 'qrcode'
        : 'phone';

  const hasSavedPhone = Boolean(
    savedLogin?.rememberPhone &&
      (savedLogin?.phoneUsername ||
        savedLogin?.phonePassword ||
        savedLogin?.hasSavedPhonePassword)
  );
  const hasSavedStudent = Boolean(
    savedLogin?.rememberStudent &&
      (savedLogin?.schoolName ||
        savedLogin?.studentId ||
        savedLogin?.studentPassword ||
        savedLogin?.hasSavedStudentPassword)
  );
  const fallbackConfigPhone = Boolean(
    !savedLogin && config?.loginMode !== 'student' && config?.username && config?.password
  );
  const fallbackConfigStudent = Boolean(
    !savedLogin &&
      config?.loginMode === 'student' &&
      (config?.schoolName || config?.studentId) &&
      config?.password
  );

  const [mode, setMode] = useState(initialMode);
  const [username, setUsername] = useState(() =>
    hasSavedPhone
      ? savedLogin.phoneUsername || ''
      : config?.loginMode !== 'student'
        ? config?.username || ''
        : ''
  );
  const [phonePassword, setPhonePassword] = useState(() =>
    hasSavedPhone
      ? savedLogin.phonePassword || ''
      : fallbackConfigPhone
        ? config?.password || ''
        : ''
  );
  const [schoolQuery, setSchoolQuery] = useState(() =>
    hasSavedStudent
      ? savedLogin.schoolName || ''
      : fallbackConfigStudent
        ? config?.schoolName || ''
        : runtime?.session?.schoolName || ''
  );
  const [selectedSchool, setSelectedSchool] = useState(() => {
    if (hasSavedStudent && savedLogin.schoolName) {
      return { schoolId: savedLogin.schoolId || '', name: savedLogin.schoolName };
    }
    if (fallbackConfigStudent && config?.schoolName) {
      return { schoolId: config?.schoolId || '', name: config.schoolName };
    }
    if (runtime?.session?.schoolName) {
      return { schoolId: runtime.session.schoolId || '', name: runtime.session.schoolName };
    }
    return null;
  });
  const [studentId, setStudentId] = useState(() =>
    hasSavedStudent
      ? savedLogin.studentId || ''
      : fallbackConfigStudent
        ? config?.studentId || ''
        : runtime?.session?.loginMode === 'student'
          ? runtime?.session?.account || ''
          : ''
  );
  const [studentPassword, setStudentPassword] = useState(() =>
    hasSavedStudent
      ? savedLogin.studentPassword || ''
      : fallbackConfigStudent
        ? config?.password || ''
        : ''
  );
  const [showPassword, setShowPassword] = useState(false);
  const [rememberCredentials, setRememberCredentials] = useState(
    () => hasSavedPhone || fallbackConfigPhone
  );
  const [rememberStudentCredentials, setRememberStudentCredentials] = useState(
    () => hasSavedStudent || fallbackConfigStudent
  );
  const [hasEncryptedPhonePassword, setHasEncryptedPhonePassword] = useState(() =>
    Boolean(savedLogin?.rememberPhone && savedLogin?.hasSavedPhonePassword && !savedLogin?.phonePassword)
  );
  const [hasEncryptedStudentPassword, setHasEncryptedStudentPassword] = useState(() =>
    Boolean(
      savedLogin?.rememberStudent && savedLogin?.hasSavedStudentPassword && !savedLogin?.studentPassword
    )
  );
  const [clearingSaved, setClearingSaved] = useState(false);
  const [proxyInput, setProxyInput] = useState(() => config?.proxy || '');
  const [showProxyInput, setShowProxyInput] = useState(() => Boolean(config?.proxy));
  const [loading, setLoading] = useState(false);
  const [restoringCookie, setRestoringCookie] = useState(false);
  const [statusInfo, setStatusInfo] = useState(null);
  const [error, setError] = useState('');
  const [fieldErrors, setFieldErrors] = useState(EMPTY_FIELD_ERRORS);
  const [dirtyFields, setDirtyFields] = useState({});
  const [schoolBlurred, setSchoolBlurred] = useState(false);
  const [isOnline, setIsOnline] = useState(() =>
    typeof navigator !== 'undefined' ? navigator.onLine !== false : true
  );

  const autoAttemptedRef = useRef(false);
  const lastImportNonceRef = useRef(cookieImportState?.nonce || 0);
  const mountedRef = useRef(true);
  const modeRef = useRef(mode);
  modeRef.current = mode;

  const usernameInputRef = useRef(null);
  const phonePasswordInputRef = useRef(null);
  const schoolInputRef = useRef(null);
  const studentIdInputRef = useRef(null);
  const studentPasswordInputRef = useRef(null);
  const proxyInputRef = useRef(null);
  const tabButtonRefs = useRef({});

  const proxyValid = isValidProxyUrl(proxyInput);
  const effectiveProxy = proxyValid ? proxyInput.trim() : '';
  const importingCookies = Boolean(cookieImportState?.importing);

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
      });
    return () => {
      active = false;
      unlisten();
    };
  }, []);

  const detectedBrowsers = runtime?.detectedBrowsers || [];
  const activeBrowser = resolveActiveBrowser(detectedBrowsers, config);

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
          if (request?.mode === 'phone') setPhonePassword('');
          else if (request?.mode === 'student') setStudentPassword('');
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
    [onLoginSuccess]
  );

  const clearError = useCallback(() => setError(''), []);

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
      setFieldErrors(EMPTY_FIELD_ERRORS);
      setSchoolBlurred(false);
    },
    [mode, cancelActiveQrSession, resetQrState]
  );

  const handleTabKeyDown = (e, idx) => {
    let nextIdx = -1;
    if (e.key === 'ArrowRight') nextIdx = (idx + 1) % LOGIN_TABS.length;
    else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + LOGIN_TABS.length) % LOGIN_TABS.length;
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = LOGIN_TABS.length - 1;
    if (nextIdx >= 0) {
      e.preventDefault();
      const targetTab = LOGIN_TABS[nextIdx];
      switchMode(targetTab.id);
      tabButtonRefs.current[targetTab.id]?.focus();
    }
  };

  const handleBrowserQrFallback = async () => {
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
  };

  const handleSubmit = async (e) => {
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

    const usingSavedPhonePw = mode === 'phone' && !phonePassword && hasEncryptedPhonePassword;
    const usingSavedStudentPw =
      mode === 'student' && !studentPassword && hasEncryptedStudentPassword;

    if (mode === 'phone') {
      const nextUsernameErr = validatePhoneAccount(username);
      const nextPasswordErr = validateLoginPassword(phonePassword, {
        useSavedPassword: usingSavedPhonePw,
        mode: 'phone',
      });
      if (nextUsernameErr || nextPasswordErr) {
        setFieldErrors((prev) => ({
          ...prev,
          username: nextUsernameErr,
          phonePassword: nextPasswordErr,
        }));
        setError('');
        if (nextUsernameErr) usernameInputRef.current?.focus();
        else phonePasswordInputRef.current?.focus();
        return;
      }
    } else if (mode === 'student') {
      const nextSchoolErr = validateSchoolName({ schoolQuery, selectedSchool });
      const nextStudentIdErr = validateStudentId(studentId);
      const nextPasswordErr = validateLoginPassword(studentPassword, {
        useSavedPassword: usingSavedStudentPw,
        mode: 'student',
      });
      if (nextSchoolErr || nextStudentIdErr || nextPasswordErr) {
        setFieldErrors((prev) => ({
          ...prev,
          school: nextSchoolErr,
          studentId: nextStudentIdErr,
          studentPassword: nextPasswordErr,
        }));
        setError('');
        if (nextSchoolErr) schoolInputRef.current?.focus();
        else if (nextStudentIdErr) studentIdInputRef.current?.focus();
        else studentPasswordInputRef.current?.focus();
        return;
      }
    }

    setFieldErrors(EMPTY_FIELD_ERRORS);

    const trimmedProxy = proxyInput.trim();
    if (trimmedProxy !== (config?.proxy || '').trim()) {
      await onSaveProxy?.(trimmedProxy);
    }

    await runLogin({
      mode,
      username: mode === 'phone' ? username.trim() : '',
      schoolId: mode === 'student' ? selectedSchool?.schoolId || '' : '',
      schoolName: mode === 'student' ? (selectedSchool?.name || schoolQuery).trim() : '',
      studentId: mode === 'student' ? studentId.trim() : '',
      password: mode === 'phone' ? phonePassword : mode === 'student' ? studentPassword : '',
      useSavedPassword: usingSavedPhonePw || usingSavedStudentPw,
      browserExe: activeBrowser?.exePath || config?.exePath || '',
      proxy: trimmedProxy,
      rememberCredentials:
        mode === 'phone'
          ? rememberCredentials
          : mode === 'student'
            ? rememberStudentCredentials
            : false,
    });
  };

  const handleClearRemembered = async (targetMode) => {
    if (clearingSaved || loading) return;
    setClearingSaved(true);
    try {
      if (onClearSavedLogin) {
        await onClearSavedLogin(targetMode);
      } else {
        await tauriApi.clearSavedLogin(targetMode);
      }
      if (!mountedRef.current) return;
      if (targetMode === 'phone') {
        setUsername('');
        setPhonePassword('');
        setHasEncryptedPhonePassword(false);
        setRememberCredentials(false);
        setFieldErrors((prev) => ({ ...prev, username: '', phonePassword: '' }));
        setDirtyFields((prev) => ({ ...prev, username: false, phonePassword: false }));
      } else if (targetMode === 'student') {
        setSchoolQuery('');
        setSelectedSchool(null);
        setStudentId('');
        setStudentPassword('');
        setHasEncryptedStudentPassword(false);
        setRememberStudentCredentials(false);
        setSchoolBlurred(false);
        setFieldErrors((prev) => ({ ...prev, school: '', studentId: '', studentPassword: '' }));
        setDirtyFields((prev) => ({
          ...prev,
          school: false,
          studentId: false,
          studentPassword: false,
        }));
      }
    } catch (err) {
      if (mountedRef.current) {
        setError(err?.message || String(err) || '清除已记住的账号密码失败');
      }
    } finally {
      if (mountedRef.current) setClearingSaved(false);
    }
  };

  const handleCancelLogin = async () => {
    try {
      await tauriApi.cancelZhsLogin();
    } catch {
      // ignore
    }
  };

  const errId = 'login-error';
  const schoolHint = schoolBlurred
    ? getUnboundSchoolHint({ schoolQuery, selectedSchool })
    : '';
  const backendFailed = runtime?.backendPhase === 'failed';

  return (
    <main className="relative flex min-h-screen items-center justify-center bg-surface px-[clamp(1rem,4vw,4rem)] py-[clamp(2rem,6vh,4rem)]">
      {onToggleTheme && (
        <div className="fixed right-5 top-5 z-20">
          <Button
            type="button"
            variant="tonal"
            size="icon"
            onClick={onToggleTheme}
            aria-label={isDark ? '切换到浅色模式' : '切换到深色模式'}
            title={isDark ? '切换到浅色模式' : '切换到深色模式'}
          >
            {isDark ? <Sun className="h-4.5 w-4.5" /> : <Moon className="h-4.5 w-4.5" />}
          </Button>
        </div>
      )}

      <div className="w-full max-w-[clamp(430px,36vw,520px)] animate-pop-in">
        <div className="mb-7 flex flex-col items-center text-center">
          <div className="mb-4 flex h-16 w-16 items-center justify-center rounded-[22px] bg-primary-container text-on-primary-container shadow-elevation-1">
            <GraduationCap className="h-9 w-9" aria-hidden="true" />
          </div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-[22px] font-semibold tracking-tight text-on-surface">
              知到 · 智慧树自动化学习助手
            </h1>
          </div>
          <p className="mt-1.5 text-sm text-on-surface-variant">
            登录智慧树账号，进入后自动识别全部课程队列
          </p>
        </div>

        <div className="rounded-[28px] bg-surface-container-low p-[clamp(1.5rem,2.4vw,2rem)] shadow-elevation-1">
          {!isOnline && (
            <div
              role="alert"
              className="mb-4 flex items-center gap-2.5 rounded-2xl bg-warning-container px-4 py-3 text-xs font-medium text-on-warning-container animate-fade-in"
            >
              <WifiOff className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>当前网络已断开，请检查网络连接后再尝试登录</span>
            </div>
          )}

          {backendFailed && (
            <div
              role="alert"
              className="mb-4 flex flex-wrap items-center justify-between gap-2.5 rounded-2xl bg-warning-container px-4 py-3 text-xs text-on-warning-container animate-fade-in"
            >
              <span className="flex min-w-0 flex-1 items-start gap-2 font-medium">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{runtime?.backendError || '内置学习引擎启动异常，扫码登录或课程同步可能受影响'}</span>
              </span>
              {onRestartBackend && (
                <Button
                  type="button"
                  size="sm"
                  onClick={onRestartBackend}
                  disabled={restartingBackend}
                >
                  {restartingBackend ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {restartingBackend ? '重启中...' : '重试启动引擎'}
                </Button>
              )}
            </div>
          )}

          {restoringCookie ? (
            <div className="flex flex-col items-center py-9 text-center">
              <div className="flex h-14 w-14 items-center justify-center rounded-full bg-primary-container text-on-primary-container">
                <Loader2 className="h-7 w-7 animate-spin" aria-hidden="true" />
              </div>
              <p className="mt-4 text-sm font-medium text-on-surface">
                {statusInfo?.message || '正在校验已保存的登录凭证并识别课程...'}
              </p>
              <p className="mt-1.5 text-xs text-on-surface-variant">
                自动使用本机 {activeBrowser?.name || '浏览器'} 后台同步课程队列
              </p>
              <Button variant="tonal" size="sm" className="mt-6" onClick={handleCancelLogin}>
                改用其他账号登录
              </Button>
            </div>
          ) : (
            <>
              <div
                role="tablist"
                aria-label="登录方式"
                className="mb-6 grid grid-cols-3 overflow-hidden rounded-full border border-outline/70"
              >
                {LOGIN_TABS.map((tab, idx) => {
                  const Icon = tab.icon;
                  const active = mode === tab.id;
                  return (
                    <button
                      key={tab.id}
                      ref={(el) => {
                        tabButtonRefs.current[tab.id] = el;
                      }}
                      id={`login-tab-${tab.id}`}
                      type="button"
                      role="tab"
                      aria-selected={active}
                      aria-controls={`login-panel-${tab.id}`}
                      tabIndex={active ? 0 : -1}
                      disabled={loading}
                      onKeyDown={(e) => handleTabKeyDown(e, idx)}
                      onClick={() => switchMode(tab.id)}
                      className={`flex h-10 items-center justify-center gap-1.5 text-[13px] font-medium transition-colors duration-150 ease-m3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary ${
                        idx > 0 ? 'border-l border-outline/70' : ''
                      } ${
                        active
                          ? 'bg-secondary-container text-on-secondary-container'
                          : 'bg-transparent text-on-surface-variant hover:bg-on-surface/[0.05] hover:text-on-surface'
                      } disabled:opacity-50`}
                    >
                      {active ? (
                        <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      ) : (
                        <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      )}
                      <span>{tab.label}</span>
                    </button>
                  );
                })}
              </div>

              <form
                id={`login-panel-${mode}`}
                role="tabpanel"
                aria-labelledby={`login-tab-${mode}`}
                noValidate
                onSubmit={handleSubmit}
                aria-describedby={error ? errId : undefined}
                className="space-y-4"
              >
                {mode === 'phone' && (
                  <PhoneLoginForm
                    username={username}
                    onChangeUsername={(val) => {
                      setUsername(val);
                      setDirtyFields((prev) => ({ ...prev, username: true }));
                      if (error) setError('');
                      if (fieldErrors.username) {
                        setFieldErrors((prev) => ({
                          ...prev,
                          username: validatePhoneAccount(val),
                        }));
                      }
                    }}
                    onBlurUsername={() => {
                      if (dirtyFields.username || username.trim()) {
                        setFieldErrors((prev) => ({
                          ...prev,
                          username: validatePhoneAccount(username),
                        }));
                      }
                    }}
                    password={phonePassword}
                    onChangePassword={(val) => {
                      setPhonePassword(val);
                      setDirtyFields((prev) => ({ ...prev, phonePassword: true }));
                      if (val) setHasEncryptedPhonePassword(false);
                      if (error) setError('');
                      if (fieldErrors.phonePassword) {
                        setFieldErrors((prev) => ({
                          ...prev,
                          phonePassword: validateLoginPassword(val, {
                            useSavedPassword: !val && hasEncryptedPhonePassword,
                            mode: 'phone',
                          }),
                        }));
                      }
                    }}
                    onBlurPassword={() => {
                      if (dirtyFields.phonePassword) {
                        setFieldErrors((prev) => ({
                          ...prev,
                          phonePassword: validateLoginPassword(phonePassword, {
                            useSavedPassword: !phonePassword && hasEncryptedPhonePassword,
                            mode: 'phone',
                          }),
                        }));
                      }
                    }}
                    showPassword={showPassword}
                    onToggleShowPassword={() => setShowPassword((s) => !s)}
                    rememberCredentials={rememberCredentials}
                    onChangeRemember={setRememberCredentials}
                    hasSavedPhone={hasSavedPhone || hasEncryptedPhonePassword}
                    loading={loading}
                    clearingSaved={clearingSaved}
                    onClearRemembered={() => void handleClearRemembered('phone')}
                    fieldErrors={{
                      username: fieldErrors.username,
                      password: fieldErrors.phonePassword,
                    }}
                    usernameInputRef={usernameInputRef}
                    passwordInputRef={phonePasswordInputRef}
                    passwordPlaceholder={
                      hasEncryptedPhonePassword
                        ? '已加密保存密码，留空可直接登录'
                        : '请输入密码'
                    }
                  />
                )}

                {mode === 'student' && (
                  <StudentLoginForm
                    schoolQuery={schoolQuery}
                    onChangeSchoolQuery={(val) => {
                      setSchoolQuery(val);
                      setDirtyFields((prev) => ({ ...prev, school: true }));
                      if (error) setError('');
                      if (fieldErrors.school) {
                        setFieldErrors((prev) => ({
                          ...prev,
                          school: validateSchoolName({ schoolQuery: val, selectedSchool: null }),
                        }));
                      }
                    }}
                    onBlurSchool={() => {
                      setSchoolBlurred(true);
                      if (dirtyFields.school) {
                        setFieldErrors((prev) => ({
                          ...prev,
                          school: validateSchoolName({ schoolQuery, selectedSchool }),
                        }));
                      }
                    }}
                    selectedSchool={selectedSchool}
                    onSelectSchool={(item) => {
                      setSelectedSchool(item);
                      if (item?.name) {
                        setFieldErrors((prev) => ({ ...prev, school: '' }));
                      }
                    }}
                    studentId={studentId}
                    onChangeStudentId={(val) => {
                      setStudentId(val);
                      setDirtyFields((prev) => ({ ...prev, studentId: true }));
                      if (error) setError('');
                      if (fieldErrors.studentId) {
                        setFieldErrors((prev) => ({
                          ...prev,
                          studentId: validateStudentId(val),
                        }));
                      }
                    }}
                    onBlurStudentId={() => {
                      if (dirtyFields.studentId || studentId.trim()) {
                        setFieldErrors((prev) => ({
                          ...prev,
                          studentId: validateStudentId(studentId),
                        }));
                      }
                    }}
                    password={studentPassword}
                    onChangePassword={(val) => {
                      setStudentPassword(val);
                      setDirtyFields((prev) => ({ ...prev, studentPassword: true }));
                      if (val) setHasEncryptedStudentPassword(false);
                      if (error) setError('');
                      if (fieldErrors.studentPassword) {
                        setFieldErrors((prev) => ({
                          ...prev,
                          studentPassword: validateLoginPassword(val, {
                            useSavedPassword: !val && hasEncryptedStudentPassword,
                            mode: 'student',
                          }),
                        }));
                      }
                    }}
                    onBlurPassword={() => {
                      if (dirtyFields.studentPassword) {
                        setFieldErrors((prev) => ({
                          ...prev,
                          studentPassword: validateLoginPassword(studentPassword, {
                            useSavedPassword: !studentPassword && hasEncryptedStudentPassword,
                            mode: 'student',
                          }),
                        }));
                      }
                    }}
                    showPassword={showPassword}
                    onToggleShowPassword={() => setShowPassword((s) => !s)}
                    rememberCredentials={rememberStudentCredentials}
                    onChangeRemember={setRememberStudentCredentials}
                    hasSavedStudent={hasSavedStudent || hasEncryptedStudentPassword}
                    effectiveProxy={effectiveProxy}
                    loading={loading}
                    clearingSaved={clearingSaved}
                    mountedRef={mountedRef}
                    onClearRemembered={() => void handleClearRemembered('student')}
                    fieldErrors={{
                      school: fieldErrors.school,
                      studentId: fieldErrors.studentId,
                      password: fieldErrors.studentPassword,
                    }}
                    schoolHint={schoolHint}
                    schoolInputRef={schoolInputRef}
                    studentIdInputRef={studentIdInputRef}
                    passwordInputRef={studentPasswordInputRef}
                    passwordPlaceholder={
                      hasEncryptedStudentPassword
                        ? '已加密保存密码，留空可直接登录'
                        : '请输入密码'
                    }
                  />
                )}

                {mode === 'qrcode' && (
                  <QrLoginPanel
                    qrState={qrState}
                    loading={loading}
                    importingCookies={importingCookies}
                    activeBrowser={activeBrowser}
                    proxyValid={proxyValid}
                    onStartQr={() => void startInAppQrLogin()}
                    onSaveQrPng={() => void handleSaveQrPng()}
                    onBrowserFallback={() => void handleBrowserQrFallback()}
                  />
                )}

                <LoginEnvBar
                  detectedBrowsers={detectedBrowsers}
                  activeBrowser={activeBrowser}
                  loading={loading}
                  importingCookies={importingCookies}
                  proxyInput={proxyInput}
                  proxyValid={proxyValid}
                  showProxyInput={showProxyInput}
                  configProxy={config?.proxy}
                  proxyInputRef={proxyInputRef}
                  onSelectBrowser={onSelectBrowser}
                  onRedetectBrowsers={onRedetectBrowsers}
                  onPickBrowserExe={onPickBrowserExe}
                  onToggleProxyInput={() => setShowProxyInput((v) => !v)}
                  onChangeProxy={(val) => {
                    setProxyInput(val);
                    if (error) setError('');
                  }}
                  onSaveProxy={onSaveProxy}
                />

                {importingCookies && (
                  <div
                    role="status"
                    className="flex items-start gap-2.5 rounded-2xl bg-primary-container px-4 py-3 text-xs leading-relaxed text-on-primary-container animate-fade-in"
                  >
                    <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden="true" />
                    <span>正在校验并导入智慧树 Cookie，完成后将自动恢复登录...</span>
                  </div>
                )}

                {loading && statusInfo && (
                  <div
                    role="status"
                    className={`flex items-start gap-2.5 rounded-2xl px-4 py-3 text-xs leading-relaxed animate-fade-in ${
                      statusInfo.needsAction
                        ? 'bg-warning-container text-on-warning-container'
                        : 'bg-primary-container text-on-primary-container'
                    }`}
                  >
                    <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden="true" />
                    <span>{statusInfo.message}</span>
                  </div>
                )}

                {error && (
                  <div
                    id={errId}
                    role="alert"
                    className="flex items-start gap-2.5 rounded-2xl bg-error-container px-4 py-3 text-[13px] leading-relaxed text-on-error-container animate-fade-in"
                  >
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{error}</span>
                  </div>
                )}

                {(mode !== 'qrcode' || loading) && (
                  <div className="flex gap-2.5 pt-2">
                    <Button
                      type="submit"
                      size="lg"
                      className="flex-1"
                      disabled={loading || importingCookies || !activeBrowser || !proxyValid}
                    >
                      {loading ? (
                        <>
                          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                          {statusInfo?.phase === 'fetching_courses' ? '正在识别课程...' : '等待登录完成...'}
                        </>
                      ) : (
                        <>
                          <LogIn className="h-4 w-4" aria-hidden="true" />
                          登录并自动识别课程
                        </>
                      )}
                    </Button>
                    {loading && (
                      <Button
                        type="button"
                        variant="tonal"
                        size="lg"
                        onClick={handleCancelLogin}
                      >
                        取消
                      </Button>
                    )}
                  </div>
                )}
              </form>
            </>
          )}
        </div>

        <div className="mt-6 flex flex-col items-center gap-2 text-center text-xs text-on-surface-variant">
          {!loading && !importingCookies && (
            <button
              type="button"
              onClick={onImportCookies}
              className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 font-medium text-primary transition-colors hover:bg-primary/10"
            >
              <Upload className="h-3.5 w-3.5" aria-hidden="true" />
              导入 Cookie
            </button>
          )}
          <p className="leading-relaxed opacity-75">
            本程序仅供学习和研究使用，请勿用于商业或非法用途。
          </p>
        </div>
      </div>
    </main>
  );
};

export default LoginView;
