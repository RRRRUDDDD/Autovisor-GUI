import { AlertCircle, Loader2, RefreshCw, WifiOff } from 'lucide-react';
import Button from '../ui/Button';

export function LoginEnvironmentAlerts({
  isOnline,
  backendFailed,
  backendError,
  restartingBackend,
  onRestartBackend,
}) {
  return (
    <>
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
            <span>{backendError || '内置学习引擎启动异常，扫码登录或课程同步可能受影响'}</span>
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
    </>
  );
}

export function CookieRestorePanel({ statusInfo, activeBrowserName, onCancel }) {
  return (
    <div className="flex flex-col items-center py-9 text-center">
      <div className="flex h-14 w-14 items-center justify-center rounded-full bg-primary-container text-on-primary-container">
        <Loader2 className="h-7 w-7 animate-spin" aria-hidden="true" />
      </div>
      <p className="mt-4 text-sm font-medium text-on-surface">
        {statusInfo?.message || '正在校验已保存的登录凭证并识别课程...'}
      </p>
      <p className="mt-1.5 text-xs text-on-surface-variant">
        自动使用本机 {activeBrowserName || '浏览器'} 后台同步课程队列
      </p>
      <Button variant="tonal" size="sm" className="mt-6" onClick={onCancel}>
        改用其他账号登录
      </Button>
    </div>
  );
}

export function LoginFormFeedback({ importingCookies, loading, statusInfo, error, errorId }) {
  return (
    <>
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
          id={errorId}
          role="alert"
          className="flex items-start gap-2.5 rounded-2xl bg-error-container px-4 py-3 text-[13px] leading-relaxed text-on-error-container animate-fade-in"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}
    </>
  );
}
