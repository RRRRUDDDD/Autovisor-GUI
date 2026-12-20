import { memo, useState } from 'react';
import {
  AlertCircle,
  ChevronDown,
  ChevronUp,
  Clock,
  Loader2,
  LogOut,
  Power,
  Settings2,
  ShieldAlert,
} from 'lucide-react';
import Button from '../ui/Button';
import { ScheduledShutdownBanner } from '../ShutdownBanner';

const ProgressAlertBanners = memo(function ProgressAlertBanners({
  status,
  running,
  runState,
  hasCriticalFailure,
  criticalFailureText,
  attentionInfo,
  errorDiagnosis,
  cancellingShutdown,
  cancelShutdownError,
  onCancelShutdown,
  onRelogin,
  onOpenSettings,
}) {
  const [showErrorDetail, setShowErrorDetail] = useState(false);

  const shutdownInfo = runState?.shutdown || null;
  const shutdownScheduled = shutdownInfo?.state === 'scheduled';
  const shutdownCancelled = shutdownInfo?.state === 'cancelled';
  const shutdownFailed = shutdownInfo?.state === 'failed';
  const shutdownArmed =
    running && runState?.shutdownOnComplete === true && !shutdownCancelled;

  return (
    <>
      {shutdownScheduled && (
        <ScheduledShutdownBanner
          shutdownInfo={shutdownInfo}
          cancelling={cancellingShutdown}
          cancelError={cancelShutdownError}
          onCancel={onCancelShutdown}
          className=""
        />
      )}

      {shutdownArmed && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-[24px] bg-warning-container/65 px-5 py-3.5 text-on-warning-container animate-fade-in"
        >
          <div className="flex min-w-0 items-start gap-2.5">
            <Power className="mt-0.5 h-4.5 w-4.5 shrink-0" aria-hidden="true" />
            <div className="min-w-0">
              <p className="text-sm font-medium">
                已开启完成后自动关机，刷课任务结束后将倒计时 60 秒自动关机。
              </p>
              {cancelShutdownError && (
                <p className="mt-1 text-xs font-medium text-error">{cancelShutdownError}</p>
              )}
            </div>
          </div>
          {onCancelShutdown && (
            <Button
              variant="outline"
              size="sm"
              onClick={onCancelShutdown}
              disabled={cancellingShutdown}
            >
              {cancellingShutdown && (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              )}
              {cancellingShutdown ? '正在取消' : '取消关机'}
            </Button>
          )}
        </div>
      )}

      {shutdownCancelled && (
        <p
          role="status"
          className="rounded-[24px] bg-surface-container-low px-5 py-3.5 text-sm text-on-surface-variant animate-fade-in"
        >
          已取消自动关机，系统不会自动关闭。
        </p>
      )}

      {shutdownFailed && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-[24px] bg-error-container px-5 py-4 text-sm text-on-error-container animate-fade-in"
        >
          <Power className="mt-0.5 h-4.5 w-4.5 shrink-0" aria-hidden="true" />
          <span>自动关机启动失败：{shutdownInfo?.error || '系统拒绝了关机请求'}</span>
        </div>
      )}

      {hasCriticalFailure && (
        <div
          role="alert"
          aria-label="正式考试异常提醒"
          className="flex items-start gap-3 rounded-[24px] bg-warning-container px-5 py-4 text-sm text-on-warning-container animate-fade-in"
        >
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
          <div className="min-w-0 space-y-1">
            <p className="font-semibold">正式考试存在未完成或异常项，请及时人工检查</p>
            <p className="text-[13px] leading-relaxed opacity-95">{criticalFailureText}</p>
            <p className="text-xs leading-relaxed opacity-80">
              为避免漏考或误关机，请检查浏览器考试页面及下方执行日志，确认作答与交卷状态。
            </p>
          </div>
        </div>
      )}

      {attentionInfo && (!hasCriticalFailure || attentionInfo.message !== criticalFailureText) && (
        <div
          role="alert"
          className="flex items-start gap-3 rounded-[24px] bg-warning-container px-5 py-4 text-sm text-on-warning-container animate-fade-in"
        >
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
          <div className="min-w-0 space-y-1">
            <p className="font-semibold">{attentionInfo.title}</p>
            <p className="text-[13px] leading-relaxed opacity-95">{attentionInfo.message}</p>
            <p className="text-xs leading-relaxed opacity-80">{attentionInfo.hint}</p>
          </div>
        </div>
      )}

      {status === 'time_limit' && !errorDiagnosis && (
        <div
          role="status"
          className="flex items-start gap-3 rounded-[24px] bg-warning-container/70 px-5 py-4 text-sm text-on-warning-container animate-fade-in"
        >
          <Clock className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
          <div className="min-w-0">
            <p className="font-semibold">已达到单门课程时长上限（正常结束）</p>
            <p className="mt-0.5 text-xs leading-relaxed opacity-90">
              本轮已按「学习参数」中设定的时长上限自动停止，并非异常报错；如需继续学完剩余课时，可调大或设为 0（不限制）后再次运行。
            </p>
          </div>
        </div>
      )}

      {errorDiagnosis && (
        <section
          role="alert"
          aria-label="任务异常诊断"
          className={`rounded-[24px] p-5 animate-fade-in ${
            errorDiagnosis.severity === 'warning'
              ? 'bg-warning-container/85 text-on-warning-container'
              : 'bg-error-container text-on-error-container'
          }`}
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex min-w-0 items-start gap-3">
              <AlertCircle className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded-full bg-surface/85 px-2.5 py-0.5 text-[11px] font-semibold text-on-surface">
                    {errorDiagnosis.badge}
                  </span>
                  {runState?.exitCode !== null &&
                    runState?.exitCode !== undefined &&
                    runState.exitCode !== 0 && (
                      <span className="font-mono text-[11px] opacity-80 tnum">
                        退出码 {runState.exitCode}
                      </span>
                    )}
                </div>
                <h2 className="mt-1.5 text-sm font-semibold">{errorDiagnosis.title}</h2>
                <p className="mt-1 text-xs leading-relaxed opacity-90">
                  {errorDiagnosis.summary}
                </p>
              </div>
            </div>
          </div>

          {errorDiagnosis.steps?.length > 0 && (
            <div className="mt-3.5 rounded-2xl bg-surface/65 px-4 py-3 text-on-surface">
              <p className="text-xs font-semibold text-on-surface">建议处理步骤</p>
              <ol className="mt-1.5 list-decimal space-y-1 pl-4 text-xs leading-relaxed text-on-surface-variant">
                {errorDiagnosis.steps.map((step, idx) => (
                  <li key={idx}>{step}</li>
                ))}
              </ol>
            </div>
          )}

          <div className="mt-3.5 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {errorDiagnosis.actions.includes('relogin') && onRelogin && (
                <Button size="sm" onClick={onRelogin}>
                  <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                  重新登录
                </Button>
              )}
              {errorDiagnosis.actions.includes('settings') && onOpenSettings && (
                <Button size="sm" variant="tonal" onClick={onOpenSettings}>
                  <Settings2 className="h-3.5 w-3.5" aria-hidden="true" />
                  前往系统设置
                </Button>
              )}
            </div>

            {errorDiagnosis.rawDetail && (
              <button
                type="button"
                onClick={() => setShowErrorDetail((v) => !v)}
                aria-expanded={showErrorDetail}
                className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium opacity-85 hover:bg-surface/35 hover:opacity-100"
              >
                {showErrorDetail ? (
                  <>
                    <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                    收起技术详情
                  </>
                ) : (
                  <>
                    <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                    查看技术详情
                  </>
                )}
              </button>
            )}
          </div>

          {showErrorDetail && errorDiagnosis.rawDetail && (
            <pre className="mt-2.5 max-h-36 overflow-auto rounded-xl bg-surface/80 p-3 font-mono text-[11px] leading-relaxed text-on-surface whitespace-pre-wrap [overflow-wrap:anywhere]">
              {errorDiagnosis.rawDetail}
            </pre>
          )}
        </section>
      )}
    </>
  );
});

export default ProgressAlertBanners;
