import { memo, useEffect, useState } from 'react';
import { Loader2, MonitorPlay } from 'lucide-react';
import Button from '../ui/Button';
import { formatElapsed, formatStartTime } from './progressMeta';

const ElapsedTimer = memo(function ElapsedTimer({ startedAt, finishedAt, running }) {
  const [nowTick, setNowTick] = useState(() => Date.now() / 1000);

  useEffect(() => {
    if (!running || finishedAt) return undefined;
    setNowTick(Date.now() / 1000);
    const timer = setInterval(() => setNowTick(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [running, finishedAt]);

  return formatElapsed(startedAt, finishedAt || (running ? nowTick : null));
});

function MasteryProgressBlock({ runState, config, isReviewMode, isQuizOnlyMode }) {
  const total = Number(runState?.masteryTotal || 0);
  const isStudyMode = !runState?.mode || runState.mode === 'study';
  const showMasteryProgress =
    (isStudyMode && runState?.catalogType === 'ai-smart' && !isReviewMode) || total > 0;
  if (!showMasteryProgress) return null;

  const done = Number(runState?.masteryDone || 0);
  const percent = Number(runState?.masteryPercent || 0);
  const average = runState?.masteryAverage;
  const target = Number(config?.masteryTarget ?? 100);
  const known = total > 0;

  return (
    <div className="mt-3 space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <span className="font-semibold text-on-surface">掌握度达标</span>
        <span className="tnum text-on-surface-variant">
          {known ? (
            <>
              {done} / {total} ·{' '}
              <strong className="font-semibold text-primary">{Math.round(percent)}%</strong>
            </>
          ) : (
            <span className="text-on-surface-variant/80">资源阶段结束后统计</span>
          )}
        </span>
      </div>
      <div
        className="h-2 w-full overflow-hidden rounded-full bg-surface-container-highest"
        role="progressbar"
        aria-label="掌握度达标进度"
        aria-valuenow={known ? Math.round(percent) : 0}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className="h-full rounded-full bg-primary transition-[width] duration-500 ease-m3"
          style={{ width: `${known ? Math.max(0, Math.min(100, percent)) : 0}%` }}
        />
      </div>
      <p className="text-[11px] leading-relaxed text-on-surface-variant">
        {known
          ? `${typeof average === 'number' ? `平均掌握度 ${average}% · ` : ''}目标 ${target}%`
          : isQuizOnlyMode
            ? '正在检测作业与掌握度'
            : '100% 只代表视频/文档刷完，掌握度还没统计'}
      </p>
    </div>
  );
}

const ProgressSidebar = memo(function ProgressSidebar({
  runState,
  config,
  status,
  running,
  isQuizOnlyMode,
  isReviewMode,
  hasCriticalFailure,
  courseIndex,
  courseTotal,
  lessonPct,
  completedLessonsCount,
  windowSupported,
  windowState,
  windowBusy,
  windowError,
  onTogglePlaybackWindow,
}) {
  return (
    <aside
      className="order-first space-y-5 animate-stagger-up lg:order-2 lg:sticky lg:top-4"
      style={{ animationDelay: '60ms' }}
    >
      <section className="rounded-[24px] bg-surface-container-low p-5">
        <div className="mb-3 flex items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-on-surface">当前进度</h2>
          {runState?.mode === 'study' && courseTotal > 0 && (
            <span className="rounded-full bg-secondary-container px-2.5 py-0.5 text-xs font-medium text-on-secondary-container tnum">
              课程 {courseIndex} / {courseTotal}
            </span>
          )}
        </div>

        <div className="mb-2 flex items-center justify-between text-xs text-on-surface-variant tnum">
          <span>
            阶段：<strong className="font-semibold text-on-surface">{runState?.stage || '等待启动'}</strong>
          </span>
          <span className="font-mono font-semibold text-primary">
            {status === 'completed' ? 100 : lessonPct}%
            {runState?.remainingMinutes !== null && runState?.remainingMinutes !== undefined
              ? ` · 剩余 ${runState.remainingMinutes} min`
              : ''}
          </span>
        </div>

        <div
          className="h-3 w-full overflow-hidden rounded-full bg-surface-container-highest"
          role="progressbar"
          aria-valuenow={lessonPct}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div
            className={`h-full rounded-full transition-[width] duration-500 ease-m3 ${
              status === 'error'
                ? 'bg-error'
                : status === 'completed'
                  ? hasCriticalFailure
                    ? 'bg-warning'
                    : 'bg-success'
                  : 'bg-primary'
            }`}
            style={{ width: `${status === 'completed' ? 100 : lessonPct}%` }}
          />
        </div>
        <p className="mt-1.5 text-xs text-on-surface-variant">
          {runState?.progressDesc || '课时播放进度'}
        </p>

        <MasteryProgressBlock
          runState={runState}
          config={config}
          isReviewMode={isReviewMode}
          isQuizOnlyMode={isQuizOnlyMode}
        />

        {running && (runState?.currentCourse || runState?.currentLesson) && (
          <div className="mt-4 flex items-start gap-3 rounded-2xl bg-primary-container/55 p-4 text-on-primary-container">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-surface-container-lowest/90 text-primary">
              <Loader2 className="h-4.5 w-4.5 animate-spin" aria-hidden="true" />
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-[11px] font-semibold uppercase tracking-wide opacity-80">
                {isQuizOnlyMode ? '正在做题' : isReviewMode ? '正在复习' : '正在学习'}
              </p>
              {runState.currentCourse && (
                <h3
                  className="mt-0.5 truncate text-sm font-semibold"
                  title={runState.currentCourse}
                >
                  {runState.currentCourse}
                </h3>
              )}
              {runState.currentLesson && (
                <p className="mt-1.5 flex items-start gap-1.5 text-xs">
                  <span className="shrink-0 rounded-full bg-primary px-2 py-0.5 text-[10px] font-medium text-on-primary">
                    课时
                  </span>
                  <span className="min-w-0 break-words">{runState.currentLesson}</span>
                </p>
              )}
              {runState.catalogType && (
                <p className="mt-1 text-[11px] opacity-75">目录适配：{runState.catalogType}</p>
              )}
            </div>
          </div>
        )}

        {running && windowSupported && (
          <div className="mt-4 space-y-1.5">
            <div className="flex items-center justify-between gap-2 rounded-2xl bg-surface-container px-3.5 py-2.5">
              <span className="flex min-w-0 items-center gap-2 text-xs text-on-surface-variant">
                <MonitorPlay className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span className="truncate">
                  {windowState.available ? (
                    <>
                      播放窗口 ·{' '}
                      <strong className="font-semibold text-on-surface">
                        {windowState.hidden ? '屏幕外' : '前台'}
                      </strong>
                    </>
                  ) : (
                    '播放窗口 · 等待浏览器就绪'
                  )}
                </span>
              </span>
              {windowState.available && (
                <Button
                  size="sm"
                  variant="tonal"
                  onClick={() => void onTogglePlaybackWindow()}
                  disabled={windowBusy}
                >
                  {windowBusy ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <MonitorPlay className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {windowState.hidden ? '显示窗口' : '移出屏幕'}
                </Button>
              )}
            </div>
            {windowError && (
              <p role="alert" className="px-1 text-[11px] font-medium text-error">
                {windowError}
              </p>
            )}
          </div>
        )}
      </section>

      <section className="rounded-[24px] bg-surface-container-low p-5">
        <h2 className="mb-3.5 text-base font-semibold text-on-surface">运行统计</h2>
        <dl className="grid grid-cols-2 gap-2.5 text-xs">
          <div className="rounded-2xl bg-surface-container p-3.5">
            <dt className="text-on-surface-variant">开始时间</dt>
            <dd className="mt-1 text-sm font-semibold text-on-surface tnum">
              {formatStartTime(runState?.startedAt)}
            </dd>
          </div>
          <div className="rounded-2xl bg-surface-container p-3.5">
            <dt className="text-on-surface-variant">运行耗时</dt>
            <dd className="mt-1 text-sm font-semibold text-on-surface tnum">
              <ElapsedTimer
                startedAt={runState?.startedAt}
                finishedAt={runState?.finishedAt}
                running={running}
              />
            </dd>
          </div>
          <div className="rounded-2xl bg-surface-container p-3.5">
            <dt className="text-on-surface-variant">本轮完成课时</dt>
            <dd className="mt-1 text-sm font-semibold text-on-surface tnum">
              {completedLessonsCount} 节
            </dd>
          </div>
          <div className="rounded-2xl bg-surface-container p-3.5">
            <dt className="text-on-surface-variant">当前课累计</dt>
            <dd className="mt-1 text-sm font-semibold text-on-surface tnum">
              {Number(runState?.courseElapsedMin || 0).toFixed(1)} min
            </dd>
          </div>
        </dl>

        {runState?.exitCode !== null && runState?.exitCode !== undefined && (
          <div className="mt-3 flex items-center justify-between rounded-2xl bg-surface-container px-4 py-2.5 text-xs">
            <span className="text-on-surface-variant">进程退出码</span>
            <span className="font-mono font-medium text-on-surface tnum">
              Exit {runState.exitCode}
            </span>
          </div>
        )}
      </section>
    </aside>
  );
});

export default ProgressSidebar;
