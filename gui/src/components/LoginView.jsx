import { GraduationCap, LogIn, Loader2, Upload, Sun, Moon } from 'lucide-react';
import Button from './ui/Button';
import PhoneLoginForm from './login/PhoneLoginForm';
import StudentLoginForm from './login/StudentLoginForm';
import QrLoginPanel from './login/QrLoginPanel';
import LoginEnvBar from './login/LoginEnvBar';
import LoginModeTabs from './login/LoginModeTabs';
import {
  CookieRestorePanel,
  LoginEnvironmentAlerts,
  LoginFormFeedback,
} from './login/LoginStatusBanners';
import { useLoginController } from './login/useLoginController';

const LOGIN_ERROR_ID = 'login-error';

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
  const {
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
    phoneFormProps,
    studentFormProps,
    qrPanelProps,
  } = useLoginController({
    runtime,
    config,
    autoRestoreCookie,
    cookieImportState,
    onLoginSuccess,
    onSaveProxy,
    onClearSavedLogin,
  });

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
          <LoginEnvironmentAlerts
            isOnline={isOnline}
            backendFailed={backendFailed}
            backendError={runtime?.backendError}
            restartingBackend={restartingBackend}
            onRestartBackend={onRestartBackend}
          />

          {restoringCookie ? (
            <CookieRestorePanel
              statusInfo={statusInfo}
              activeBrowserName={activeBrowser?.name}
              onCancel={handleCancelLogin}
            />
          ) : (
            <>
              <LoginModeTabs
                mode={mode}
                loading={loading}
                tabButtonRefs={tabButtonRefs}
                onSwitchMode={switchMode}
                onTabKeyDown={handleTabKeyDown}
              />

              <form
                id={`login-panel-${mode}`}
                role="tabpanel"
                aria-labelledby={`login-tab-${mode}`}
                noValidate
                onSubmit={handleSubmit}
                aria-describedby={error ? LOGIN_ERROR_ID : undefined}
                className="space-y-4"
              >
                {mode === 'phone' && <PhoneLoginForm {...phoneFormProps} />}
                {mode === 'student' && <StudentLoginForm {...studentFormProps} />}
                {mode === 'qrcode' && <QrLoginPanel {...qrPanelProps} />}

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
                  onToggleProxyInput={toggleProxyInput}
                  onChangeProxy={handleChangeProxy}
                  onSaveProxy={onSaveProxy}
                />

                <LoginFormFeedback
                  importingCookies={importingCookies}
                  loading={loading}
                  statusInfo={statusInfo}
                  error={error}
                  errorId={LOGIN_ERROR_ID}
                />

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
                          {statusInfo?.phase === 'fetching_courses'
                            ? '正在识别课程...'
                            : '等待登录完成...'}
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
