import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Loader2,
  Play,
  StopCircle,
} from 'lucide-react';

export const MODE_LABELS = {
  study: '自动学习进度监控',
  check_browser: '浏览器与登录状态检查',
  check_course: '课程目录结构只读检测',
  import_cookies: '导入智慧树 Cookie',
};

export function formatElapsed(startSec, endSec) {
  if (!startSec) return '--';
  const end = endSec || Date.now() / 1000;
  const total = Math.max(0, Math.floor(end - startSec));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}时 ${String(m).padStart(2, '0')}分 ${String(s).padStart(2, '0')}秒`;
  return `${m}分 ${String(s).padStart(2, '0')}秒`;
}

export function formatStartTime(sec) {
  if (!sec) return '--';
  const d = new Date(sec * 1000);
  return d.toLocaleTimeString('zh-CN', { hour12: false });
}

export function resolveCriticalFailure(runState) {
  const hasCriticalFailure = Boolean(
    runState?.criticalFailure === true ||
      (typeof runState?.criticalFailure === 'string' && runState.criticalFailure.trim())
  );
  const criticalFailureText =
    String(
      runState?.criticalFailureReason ||
        (typeof runState?.criticalFailure === 'string' ? runState.criticalFailure : '') ||
        runState?.attentionMessage ||
        runState?.needsAttention ||
        ''
    ).trim() || '正式考试存在未完成或异常项，请人工检查';
  return { hasCriticalFailure, criticalFailureText };
}

export function getProgressStatusMeta({
  status,
  effectiveStopping,
  isQuizOnlyMode,
  isReviewMode,
  mode,
  hasCriticalFailure,
}) {
  switch (status) {
    case 'stopping':
      return {
        text: '正在停止',
        badgeCls: 'bg-surface-container-highest text-on-surface-variant',
        icon: Loader2,
      };
    case 'running':
      return effectiveStopping
        ? {
            text: '正在停止',
            badgeCls: 'bg-surface-container-highest text-on-surface-variant',
            icon: Loader2,
          }
        : {
            text: isQuizOnlyMode
              ? '做题中'
              : isReviewMode
                ? '复习中'
                : mode === 'study'
                  ? '学习中'
                  : '执行中',
            badgeCls: isQuizOnlyMode
              ? 'bg-secondary-container text-on-secondary-container'
              : isReviewMode
                ? 'bg-tertiary-container text-on-tertiary-container'
                : 'bg-primary-container text-on-primary-container',
            icon: Play,
          };
    case 'completed':
      if (hasCriticalFailure) {
        return {
          text: '已完成（考试异常）',
          badgeCls: 'bg-warning-container text-on-warning-container',
          icon: AlertCircle,
        };
      }
      return {
        text: '已完成',
        badgeCls: 'bg-success-container text-on-success-container',
        icon: CheckCircle2,
      };
    case 'time_limit':
      return {
        text: '已达时限',
        badgeCls: 'bg-warning-container text-on-warning-container',
        icon: Clock,
      };
    case 'error':
      return {
        text: '异常结束',
        badgeCls: 'bg-error-container text-on-error-container',
        icon: AlertCircle,
      };
    case 'stopped':
    case 'cancelled':
      return {
        text: '已停止',
        badgeCls: 'bg-surface-container-highest text-on-surface-variant',
        icon: StopCircle,
      };
    default:
      return {
        text: '就绪',
        badgeCls: 'bg-surface-container-highest text-on-surface-variant',
        icon: Clock,
      };
  }
}
