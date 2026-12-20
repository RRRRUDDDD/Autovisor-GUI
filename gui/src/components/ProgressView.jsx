import { memo, useMemo } from 'react';
import { ArrowLeft, MonitorPlay } from 'lucide-react';
import Button from './ui/Button';
import ExecutionLog from './ExecutionLog';
import ProgressHeaderBar from './progress/ProgressHeaderBar';
import ProgressAlertBanners from './progress/ProgressAlertBanners';
import ProgressSidebar from './progress/ProgressSidebar';
import CompletedLessonsCard from './progress/CompletedLessonsCard';
import { usePlaybackWindowControl } from './progress/usePlaybackWindowControl';
import { getProgressStatusMeta, resolveCriticalFailure } from './progress/progressMeta';
import { diagnoseAttention, diagnoseRunError } from '../lib/errorDiagnosis';
import { useRunStateMeta, useRunStateStore } from '../lib/runStateStore';

const EMPTY_LOGS = [];
const EMPTY_COMPLETED_LESSONS = [];

const ProgressView = memo(function ProgressView({
  runState: runStateProp,
  config,
  runtime,
  onBack,
  onStop,
  onRestart,
  onOpenPath,
  onOpenSettings,
  onRelogin,
  onCancelShutdown,
  onToggleDebugLog,
  stopping = false,
  cancellingShutdown = false,
  cancelShutdownError = '',
}) {
  const store = useRunStateStore();
  const storeMetaState = useRunStateMeta();
  const hasExplicitRunState = runStateProp !== undefined;
  const runState = hasExplicitRunState ? runStateProp : storeMetaState;
  const isWindows = !runtime?.platform || runtime.platform === 'windows';

  const status = runState?.status || 'idle';
  const isStoppingState = status === 'stopping';
  const effectiveStopping = stopping || isStoppingState;
  const running = status === 'running' || isStoppingState;
  const isQuizOnlyMode = runState?.mode === 'study' && Boolean(runState?.quizOnlyMode);
  const isReviewMode =
    runState?.mode === 'study' && !isQuizOnlyMode && Boolean(runState?.reviewMode);
  const terminal = ['completed', 'error', 'cancelled', 'stopped', 'time_limit'].includes(status);
  const hasLogs = hasExplicitRunState
    ? Boolean(runStateProp?.logs?.length)
    : Boolean(runState?.hasLogs);

  const { hasCriticalFailure, criticalFailureText } = resolveCriticalFailure(runState);
  const errorDiagnosis = useMemo(() => {
    if (!runState) return null;
    const fullForDiagnosis = hasExplicitRunState
      ? runStateProp
      : store?.getSnapshot() || runState;
    return diagnoseRunError(fullForDiagnosis);
  }, [hasExplicitRunState, runStateProp, runState, store]);
  const attentionInfo = useMemo(
    () => (status === 'running' ? diagnoseAttention(runState?.needsAttention) : null),
    [status, runState?.needsAttention]
  );

  const {
    windowState,
    windowBusy,
    windowError,
    windowSupported,
    togglePlaybackWindow,
  } = usePlaybackWindowControl({ running, isWindows });

  if (status === 'idle' && !hasLogs) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center rounded-[28px] bg-surface-container-low px-8 py-20 text-center animate-stagger-up">
        <div className="flex h-16 w-16 items-center justify-center rounded-[22px] bg-primary-container text-on-primary-container">
          <MonitorPlay className="h-8 w-8" aria-hidden="true" />
        </div>
        <h2 className="mt-5 text-lg font-semibold text-on-surface">当前暂无运行中的学习任务</h2>
        <p className="mt-2 max-w-md text-sm leading-relaxed text-on-surface-variant">
          在「自动学习」勾选课程并启动后，这里会实时展示播放进度、当前课时、累计时长和终端日志。
        </p>
        <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
          <Button onClick={onBack}>
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            前往课程队列
          </Button>
        </div>
      </div>
    );
  }

  const statusMeta = getProgressStatusMeta({
    status,
    effectiveStopping,
    isQuizOnlyMode,
    isReviewMode,
    mode: runState?.mode,
    hasCriticalFailure,
  });

  const lessonPct = Math.max(0, Math.min(100, Math.round(runState?.lessonProgress || 0)));
  const courseTotal =
    runState?.courseTotal || (config?.courses || []).filter((c) => c.enabled).length;
  const courseIndex = runState?.courseIndex || 0;
  const completedLessons = runState?.completedLessons || EMPTY_COMPLETED_LESSONS;

  return (
    <div className="space-y-5 pb-6">
      <ProgressHeaderBar
        statusMeta={statusMeta}
        mode={runState?.mode}
        isQuizOnlyMode={isQuizOnlyMode}
        isReviewMode={isReviewMode}
        running={running}
        terminal={terminal}
        effectiveStopping={effectiveStopping}
        onStop={onStop}
        onRestart={onRestart}
        onBack={onBack}
      />

      <ProgressAlertBanners
        status={status}
        running={running}
        runState={runState}
        hasCriticalFailure={hasCriticalFailure}
        criticalFailureText={criticalFailureText}
        attentionInfo={attentionInfo}
        errorDiagnosis={errorDiagnosis}
        cancellingShutdown={cancellingShutdown}
        cancelShutdownError={cancelShutdownError}
        onCancelShutdown={onCancelShutdown}
        onRelogin={onRelogin}
        onOpenSettings={onOpenSettings}
      />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_clamp(20rem,28vw,25rem)] lg:items-start">
        <ProgressSidebar
          runState={runState}
          config={config}
          status={status}
          running={running}
          isQuizOnlyMode={isQuizOnlyMode}
          isReviewMode={isReviewMode}
          hasCriticalFailure={hasCriticalFailure}
          courseIndex={courseIndex}
          courseTotal={courseTotal}
          lessonPct={lessonPct}
          completedLessonsCount={completedLessons.length}
          windowSupported={windowSupported}
          windowState={windowState}
          windowBusy={windowBusy}
          windowError={windowError}
          onTogglePlaybackWindow={togglePlaybackWindow}
        />

        <div className="min-w-0 space-y-5 lg:order-1 animate-stagger-up">
          <CompletedLessonsCard completedLessons={completedLessons} />

          <ExecutionLog
            logs={hasExplicitRunState ? runStateProp?.logs || EMPTY_LOGS : undefined}
            truncated={Boolean(runState?.logsTruncated)}
            logFilePath={runState?.logFilePath || ''}
            onOpenLogFile={onOpenPath}
            debugEnabled={Boolean(config?.enableDebugLog)}
            onToggleDebug={onToggleDebugLog}
          />
        </div>
      </div>
    </div>
  );
});

export default ProgressView;
