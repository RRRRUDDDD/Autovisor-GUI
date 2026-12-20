import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ScrollText, FolderOpen, Copy, Search, ArrowDownToLine, Pause } from 'lucide-react';
import Button from './ui/Button';
import {
  LOG_LIMIT,
  formatLogsForCopy,
  getLogMeta,
  matchesLogFilter,
} from '../lib/logPresentation';
import { useRunLogs } from '../lib/runStateStore';

const levelColors = {
  error: 'text-rose-300',
  warning: 'text-amber-300',
  success: 'text-emerald-300',
  info: 'text-slate-200',
  debug: 'text-slate-400',
};
const copyNotice = '已遮盖常见敏感字段（API Key、手机号、密码），分享前仍需自行检查';
const ESTIMATED_ROW_HEIGHT = 22;
const OVERSCAN = 15;
const VIRTUALIZE_THRESHOLD = 60;
const FALLBACK_VIEWPORT_HEIGHT = 480;

const ExecutionLog = memo(function ExecutionLog({
  logs: logsProp,
  truncated = false,
  logFilePath = '',
  onOpenLogFile,
  debugEnabled = false,
  onToggleDebug,
}) {
  const storeLogs = useRunLogs();
  const logs = logsProp !== undefined ? logsProp : storeLogs;

  const [level, setLevel] = useState('all');
  const [query, setQuery] = useState('');
  const [following, setFollowing] = useState(true);
  const [copyStatus, setCopyStatus] = useState('');
  const [manualText, setManualText] = useState(null);
  const [copying, setCopying] = useState(false);
  const [scrollState, setScrollState] = useState({
    scrollTop: 0,
    viewportHeight: FALLBACK_VIEWPORT_HEIGHT,
  });
  const containerRef = useRef(null);
  const manuallyPaused = useRef(false);
  const mounted = useRef(true);
  const autoScrollRafRef = useRef(null);
  const scrollEventRafRef = useRef(null);

  // 单次遍历完成过滤 + 展示结构映射（依托 getLogMeta WeakMap 预计算）
  const displayLogs = useMemo(() => {
    const queryLower = String(query || '').trim().toLowerCase();
    const out = [];
    const list = logs || [];
    for (let i = 0; i < list.length; i += 1) {
      const entry = list[i];
      const meta = getLogMeta(entry);
      if (!matchesLogFilter(meta, level, queryLower)) continue;
      out.push({
        seq: entry.seq,
        time: meta.formattedTime,
        level: meta.normalizedLevel,
        color: levelColors[meta.normalizedLevel] || 'text-slate-300',
        message: entry.message,
        raw: entry,
      });
    }
    return out;
  }, [logs, level, query]);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (autoScrollRafRef.current !== null) {
        cancelAnimationFrame(autoScrollRafRef.current);
        autoScrollRafRef.current = null;
      }
      if (scrollEventRafRef.current !== null) {
        cancelAnimationFrame(scrollEventRafRef.current);
        scrollEventRafRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return undefined;
    const syncViewport = () => {
      const h = container.clientHeight || FALLBACK_VIEWPORT_HEIGHT;
      setScrollState((prev) => (prev.viewportHeight === h ? prev : { ...prev, viewportHeight: h }));
    };
    syncViewport();
    if (typeof ResizeObserver === 'function') {
      const ro = new ResizeObserver(syncViewport);
      ro.observe(container);
      return () => ro.disconnect();
    }
    return undefined;
  }, []);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || !following) return undefined;
    if (autoScrollRafRef.current !== null) {
      cancelAnimationFrame(autoScrollRafRef.current);
    }
    autoScrollRafRef.current = requestAnimationFrame(() => {
      autoScrollRafRef.current = null;
      const el = containerRef.current;
      if (!el) return;
      el.scrollTop = el.scrollHeight;
      const nextTop = el.scrollTop;
      const nextHeight = el.clientHeight || FALLBACK_VIEWPORT_HEIGHT;
      setScrollState((prev) =>
        prev.scrollTop === nextTop && prev.viewportHeight === nextHeight
          ? prev
          : { scrollTop: nextTop, viewportHeight: nextHeight }
      );
    });
    return () => {
      if (autoScrollRafRef.current !== null) {
        cancelAnimationFrame(autoScrollRafRef.current);
        autoScrollRafRef.current = null;
      }
    };
  }, [displayLogs, following]);

  const handleScroll = useCallback((event) => {
    const container = event.currentTarget;
    if (!manuallyPaused.current) {
      const atBottom =
        container.scrollHeight - container.scrollTop - container.clientHeight <= 24;
      setFollowing((prev) => (prev === atBottom ? prev : atBottom));
    }
    if (scrollEventRafRef.current !== null) return;
    scrollEventRafRef.current = requestAnimationFrame(() => {
      scrollEventRafRef.current = null;
      const el = containerRef.current;
      if (!el) return;
      const nextTop = el.scrollTop;
      const nextHeight = el.clientHeight || FALLBACK_VIEWPORT_HEIGHT;
      setScrollState((prev) =>
        Math.abs(prev.scrollTop - nextTop) < ESTIMATED_ROW_HEIGHT &&
        prev.viewportHeight === nextHeight
          ? prev
          : { scrollTop: nextTop, viewportHeight: nextHeight }
      );
    });
  }, []);

  // 轻量窗口虚拟化：超长日志仅渲染可视区 ± overscan 行，降低常驻 DOM 节点数
  const totalCount = displayLogs.length;
  const shouldVirtualize = totalCount > VIRTUALIZE_THRESHOLD;
  let startIndex = 0;
  let endIndex = totalCount;
  let topSpacerHeight = 0;
  let bottomSpacerHeight = 0;

  if (shouldVirtualize) {
    const viewport = scrollState.viewportHeight || FALLBACK_VIEWPORT_HEIGHT;
    const visibleRows = Math.max(10, Math.ceil(viewport / ESTIMATED_ROW_HEIGHT));
    if (following && scrollState.scrollTop === 0) {
      startIndex = Math.max(0, totalCount - visibleRows - OVERSCAN);
      endIndex = totalCount;
    } else {
      startIndex = Math.max(0, Math.floor(scrollState.scrollTop / ESTIMATED_ROW_HEIGHT) - OVERSCAN);
      endIndex = Math.min(totalCount, startIndex + visibleRows + OVERSCAN * 2);
    }
    topSpacerHeight = startIndex * ESTIMATED_ROW_HEIGHT;
    bottomSpacerHeight = Math.max(0, (totalCount - endIndex) * ESTIMATED_ROW_HEIGHT);
  }

  const visibleLogs = shouldVirtualize
    ? displayLogs.slice(startIndex, endIndex)
    : displayLogs;

  const copy = async () => {
    if (copying) return;
    const text = formatLogsForCopy(displayLogs.map((item) => item.raw));
    setCopying(true);
    setManualText(null);
    try {
      if (!navigator.clipboard?.writeText) throw new Error('unavailable');
      await navigator.clipboard.writeText(text);
      if (mounted.current) setCopyStatus(`已复制当前匹配日志。${copyNotice}`);
    } catch (error) {
      if (mounted.current) {
        setManualText(text);
        setCopyStatus(
          `${error?.message === 'unavailable' ? '当前环境不支持剪贴板' : '剪贴板写入被拒绝或失败'}，请手动复制下方文本。${copyNotice}`
        );
      }
    } finally {
      if (mounted.current) setCopying(false);
    }
  };

  return (
    <section
      aria-label="日志工具"
      className="min-w-0 overflow-hidden rounded-[24px] bg-surface-container-low"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 px-5 pt-5 pb-3">
        <div className="flex items-center gap-2.5">
          <h2 className="flex items-center gap-2 text-base font-semibold text-on-surface">
            <ScrollText className="h-4.5 w-4.5 text-primary" aria-hidden="true" />
            执行日志
          </h2>
          <span
            role="status"
            title={`界面最多保留最近 ${LOG_LIMIT} 条日志`}
            className="rounded-full bg-surface-container-high px-2.5 py-0.5 text-xs text-on-surface-variant tnum"
          >
            匹配 {displayLogs.length} / {logs.length} 条
          </span>
        </div>
        <div className="flex items-center gap-2">
          {logFilePath && onOpenLogFile && (
            <Button variant="tonal" size="sm" onClick={() => onOpenLogFile(logFilePath)}>
              <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
              打开日志文件
            </Button>
          )}
        </div>
      </div>

      <div className="space-y-3 px-5 pb-5">
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="日志级别"
            value={level}
            onChange={(event) => setLevel(event.target.value)}
            className="h-9 rounded-xl border border-outline/60 bg-surface-container-lowest px-3 py-1 text-xs leading-normal text-on-surface focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/25"
          >
            <option value="all">全部级别</option>
            <option value="info">常规（隐藏调试）</option>
            <option value="warnings">错误与警告</option>
            <option value="errors">仅错误</option>
          </select>
          <div className="relative min-w-0 flex-1 basis-40">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-on-surface-variant"
              aria-hidden="true"
            />
            <input
              type="search"
              aria-label="搜索日志"
              placeholder="搜索日志关键词"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              className="h-9 w-full rounded-full bg-surface-container-highest pl-8 pr-3.5 text-xs text-on-surface placeholder:text-on-surface-variant/80 focus:outline-none focus:ring-2 focus:ring-primary"
            />
          </div>
          {onToggleDebug && (
            <label className="flex h-9 cursor-pointer items-center gap-1.5 rounded-full bg-surface-container px-3 text-xs text-on-surface-variant hover:text-on-surface">
              <input
                type="checkbox"
                checked={Boolean(debugEnabled)}
                className="h-3.5 w-3.5 rounded accent-primary"
                onChange={(event) => onToggleDebug(event.target.checked)}
              />
              调试日志
            </label>
          )}
          <Button
            variant={following ? 'ghost' : 'primary-tonal'}
            size="sm"
            aria-pressed={following}
            onClick={() => {
              if (following) {
                manuallyPaused.current = true;
                setFollowing(false);
              } else {
                manuallyPaused.current = false;
                setFollowing(true);
                if (containerRef.current) {
                  containerRef.current.scrollTop = containerRef.current.scrollHeight;
                }
              }
            }}
          >
            {following ? (
              <>
                <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                自动跟随中
              </>
            ) : (
              <>
                <ArrowDownToLine className="h-3.5 w-3.5" aria-hidden="true" />
                回到最新
              </>
            )}
          </Button>
          <Button variant="tonal" size="sm" onClick={copy} disabled={!displayLogs.length || copying}>
            <Copy className="h-3.5 w-3.5" aria-hidden="true" />
            {copying ? '复制中' : '复制当前结果'}
          </Button>
        </div>

        {truncated && (
          <p className="text-xs text-on-surface-variant">
            较早的日志已省略，完整输出已保存在 Autovisor GUI 日志文件中。
          </p>
        )}

        <div
          ref={containerRef}
          role="log"
          aria-label="执行日志"
          aria-live="off"
          tabIndex={0}
          onScroll={handleScroll}
          className="min-h-[12rem] max-h-[clamp(18rem,48vh,38rem)] overflow-y-auto overscroll-contain rounded-2xl bg-[#12151C] p-4 font-mono text-xs leading-relaxed text-slate-200 [overflow-wrap:anywhere] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          {!displayLogs.length ? (
            <p className="text-slate-400">
              {logs.length ? '没有匹配的日志，请调整级别或关键词。' : '等待 Autovisor GUI 输出日志...'}
            </p>
          ) : (
            <>
              {topSpacerHeight > 0 && (
                <div style={{ height: topSpacerHeight }} aria-hidden="true" />
              )}
              {visibleLogs.map((entry) => (
                <div key={entry.seq} data-log-row="true" className="mb-0.5 whitespace-pre-wrap">
                  <span className="mr-2 text-slate-500 tnum">[{entry.time}]</span>
                  <span className="mr-2 text-slate-400 uppercase">[{entry.level}]</span>
                  <span className={entry.color}>{entry.message}</span>
                </div>
              ))}
              {bottomSpacerHeight > 0 && (
                <div style={{ height: bottomSpacerHeight }} aria-hidden="true" />
              )}
            </>
          )}
        </div>

        {copyStatus && (
          <p role="status" className="text-xs text-on-surface-variant">
            {copyStatus}
          </p>
        )}
        {manualText !== null && (
          <div className="space-y-2">
            <textarea
              aria-label="手动复制日志"
              readOnly
              value={manualText}
              rows={6}
              onFocus={(event) => event.target.select()}
              className="w-full rounded-2xl border border-outline/60 bg-surface-container-lowest p-3.5 font-mono text-xs text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
            />
            <Button size="sm" variant="ghost" onClick={() => setManualText(null)}>
              关闭手动复制
            </Button>
          </div>
        )}
      </div>
    </section>
  );
});

export default ExecutionLog;
