import { memo, useEffect, useRef, useState } from 'react';
import { ArrowLeft, Loader2, RotateCcw, StopCircle } from 'lucide-react';
import Button from '../ui/Button';
import { MODE_LABELS } from './progressMeta';

const ProgressHeaderBar = memo(function ProgressHeaderBar({
  statusMeta,
  mode,
  isQuizOnlyMode,
  isReviewMode,
  running,
  terminal,
  effectiveStopping,
  onStop,
  onRestart,
  onBack,
}) {
  const [stopConfirming, setStopConfirming] = useState(false);
  const stopConfirmTimer = useRef(null);

  useEffect(() => {
    return () => {
      if (stopConfirmTimer.current) clearTimeout(stopConfirmTimer.current);
    };
  }, []);

  const clearStopConfirm = () => {
    if (stopConfirmTimer.current) {
      clearTimeout(stopConfirmTimer.current);
      stopConfirmTimer.current = null;
    }
    setStopConfirming(false);
  };

  const handleStopClick = async () => {
    if (effectiveStopping || !running) return;
    if (!stopConfirming) {
      setStopConfirming(true);
      stopConfirmTimer.current = setTimeout(() => {
        stopConfirmTimer.current = null;
        setStopConfirming(false);
      }, 5000);
      return;
    }
    clearStopConfirm();
    await onStop();
  };

  const StatusIcon = statusMeta.icon;

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-[24px] bg-surface-container-low px-5 py-3.5 animate-stagger-up">
      <div className="flex min-w-0 items-center gap-3">
        <span
          className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold ${statusMeta.badgeCls}`}
        >
          <StatusIcon
            className={`h-3.5 w-3.5 ${running && effectiveStopping ? 'animate-spin' : ''}`}
            aria-hidden="true"
          />
          {statusMeta.text}
        </span>
        <span className="truncate text-sm font-semibold text-on-surface">
          {isQuizOnlyMode
            ? '做题模式进度监控（仅作业/考试）'
            : isReviewMode
              ? '复习模式进度监控（刷习惯分）'
              : MODE_LABELS[mode] || '学习进度监控'}
        </span>
      </div>

      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {running && (
          <Button
            variant={stopConfirming ? 'destructive' : 'destructive-tonal'}
            size="sm"
            onClick={handleStopClick}
            onBlur={clearStopConfirm}
            disabled={effectiveStopping}
          >
            {effectiveStopping ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <StopCircle className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {effectiveStopping ? '正在停止' : stopConfirming ? '确认停止' : '停止任务'}
          </Button>
        )}
        {terminal && mode === 'study' && (
          <Button variant="tonal" size="sm" onClick={onRestart}>
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            再次运行
          </Button>
        )}
        <Button onClick={onBack} size="sm" variant={terminal ? 'default' : 'outline'}>
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          返回课程配置
        </Button>
      </div>
    </div>
  );
});

export default ProgressHeaderBar;
