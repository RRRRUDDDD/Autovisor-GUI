import { createContext, useContext, useSyncExternalStore } from 'react';
import { getLogMeta, LOG_LIMIT } from './logPresentation';

const EMPTY_LOGS = [];
const NOOP_SUBSCRIBE = () => () => {};
const TERMINAL_STATUSES = new Set(['completed', 'time_limit', 'error', 'cancelled']);

function sameShutdown(a, b) {
  if (a === b) return true;
  if (!a || !b) return false;
  return (
    a.state === b.state &&
    a.delaySeconds === b.delaySeconds &&
    a.scheduledAt === b.scheduledAt &&
    a.shutdownAt === b.shutdownAt &&
    a.error === b.error
  );
}

function lastLogSeq(logs) {
  if (!Array.isArray(logs) || logs.length === 0) return 0;
  const last = logs[logs.length - 1];
  return typeof last?.seq === 'number' ? last.seq : 0;
}

function isStaleSnapshot(prev, incoming) {
  if (!prev || typeof prev !== 'object' || !incoming || typeof incoming !== 'object') {
    return false;
  }
  const prevRunId = Number(prev.runId || 0);
  const incRunId = Number(incoming.runId || 0);
  if (incRunId > 0 && prevRunId > incRunId) {
    return true;
  }
  const sameRun =
    incRunId > 0 && prevRunId > 0
      ? prevRunId === incRunId
      : incoming.startedAt != null && prev.startedAt === incoming.startedAt;
  if (!sameRun) {
    return false;
  }
  const prevRev = Number(prev.revision || 0);
  const incRev = Number(incoming.revision || 0);
  if (incRev > 0 && prevRev > incRev) {
    return true;
  }
  if (
    TERMINAL_STATUSES.has(prev.status) &&
    (incoming.status === 'running' || incoming.status === 'stopping')
  ) {
    return true;
  }
  return lastLogSeq(prev.logs) > lastLogSeq(incoming.logs);
}

export function applyRunStatePayload(prev, payload) {
  if (payload === null || payload === undefined) {
    return null;
  }
  if (typeof payload !== 'object') {
    return prev;
  }

  if (payload.__delta === 'log') {
    const incoming = Array.isArray(payload.entries) ? payload.entries : [];
    const base = prev && typeof prev === 'object' ? prev : { status: 'idle', logs: [] };
    const prevRunId = Number(base.runId || 0);
    const incRunId = Number(payload.runId || 0);
    if (incRunId > 0 && prevRunId > 0 && incRunId < prevRunId) {
      return prev;
    }
    const runAdvanced = incRunId > 0 && prevRunId > 0 && incRunId > prevRunId;
    const existingLogs = runAdvanced
      ? []
      : Array.isArray(base.logs)
        ? base.logs
        : [];
    let lastSeq = lastLogSeq(existingLogs);
    const toAppend = [];
    for (const entry of incoming) {
      if (entry && typeof entry.seq === 'number' && entry.seq > lastSeq) {
        lastSeq = entry.seq;
        getLogMeta(entry);
        toAppend.push(entry);
      }
    }
    const prevTruncated = runAdvanced ? false : Boolean(base.logsTruncated);
    const nextTruncated = Boolean(prevTruncated || payload.logsTruncated);
    const nextRunId = incRunId > prevRunId ? incRunId : prevRunId;
    const nextRevision = runAdvanced
      ? Number(payload.revision || 0)
      : Math.max(Number(base.revision || 0), Number(payload.revision || 0));
    if (
      !runAdvanced &&
      toAppend.length === 0 &&
      nextTruncated === Boolean(base.logsTruncated) &&
      nextRunId === prevRunId &&
      nextRevision === Number(base.revision || 0)
    ) {
      return prev;
    }
    let nextLogs = toAppend.length > 0 ? existingLogs.concat(toAppend) : existingLogs;
    let truncated = nextTruncated;
    if (nextLogs.length > LOG_LIMIT) {
      nextLogs = nextLogs.slice(nextLogs.length - LOG_LIMIT);
      truncated = true;
    }
    return {
      ...base,
      ...(nextRunId > 0 ? { runId: nextRunId } : {}),
      ...(nextRevision > 0 ? { revision: nextRevision } : {}),
      logs: nextLogs,
      logsTruncated: truncated,
    };
  }

  if (payload.__delta === 'state') {
    const { __delta: _ignore, ...patch } = payload;
    const base = prev && typeof prev === 'object' ? prev : { logs: [] };
    const prevRunId = Number(base.runId || 0);
    const incRunId = Number(patch.runId || 0);
    if (incRunId > 0 && prevRunId > 0) {
      if (incRunId < prevRunId) return prev;
      const prevRev = Number(base.revision || 0);
      const incRev = Number(patch.revision || 0);
      if (incRunId === prevRunId && incRev > 0 && prevRev > incRev) {
        return prev;
      }
    }
    const runAdvanced = incRunId > 0 && prevRunId > 0 && incRunId > prevRunId;
    const nextShutdown = sameShutdown(base.shutdown ?? null, patch.shutdown ?? null)
      ? (base.shutdown ?? null)
      : (patch.shutdown ?? null);
    const nextRevision = runAdvanced
      ? Number(patch.revision || 0)
      : Math.max(Number(base.revision || 0), Number(patch.revision || 0));
    const rawCritical = 'criticalFailure' in patch ? patch.criticalFailure : runAdvanced ? false : base.criticalFailure;
    const hasStringCritical = typeof rawCritical === 'string' && rawCritical.trim().length > 0;
    const nextCriticalFailure = Boolean(hasStringCritical || rawCritical === true);
    const nextCriticalFailureReason = String(
      ('criticalFailureReason' in patch
        ? patch.criticalFailureReason
        : runAdvanced
          ? ''
          : base.criticalFailureReason) ||
        (hasStringCritical ? rawCritical.trim() : '')
    ).trim();
    return {
      ...base,
      ...patch,
      ...(nextRevision > 0 ? { revision: nextRevision } : {}),
      shutdown: nextShutdown,
      criticalFailure: nextCriticalFailure,
      criticalFailureReason: nextCriticalFailureReason,
      // 保留既有 logs 引用，避免进度刷新导致 memo(ExecutionLog) 失效；新 run 提前到达时清空旧日志
      logs: runAdvanced ? [] : Array.isArray(base.logs) ? base.logs : [],
      logsTruncated: runAdvanced
        ? Boolean(patch.logsTruncated)
        : Boolean(base.logsTruncated || patch.logsTruncated),
    };
  }

  // 全量快照（get_run_state / start / stop / snapshot / 兼容旧版全量 state 事件）
  if (isStaleSnapshot(prev, payload)) {
    return prev;
  }
  if (Array.isArray(payload.logs)) {
    for (const entry of payload.logs) {
      getLogMeta(entry);
    }
  }
  const nextShutdown = sameShutdown(prev?.shutdown ?? null, payload.shutdown ?? null)
    ? (prev?.shutdown ?? null)
    : (payload.shutdown ?? null);
  const rawCritical = payload.criticalFailure;
  const hasStringCritical = typeof rawCritical === 'string' && rawCritical.trim().length > 0;
  return {
    ...payload,
    criticalFailure: Boolean(hasStringCritical || rawCritical === true),
    criticalFailureReason: String(
      payload.criticalFailureReason || (hasStringCritical ? rawCritical.trim() : '')
    ).trim(),
    shutdown: nextShutdown,
  };
}

function extractMetaSlice(state) {
  if (!state || typeof state !== 'object') return null;
  const { logs, ...rest } = state;
  return {
    ...rest,
    hasLogs: Array.isArray(logs) && logs.length > 0,
  };
}

export function createRunStateStore(initialState = null) {
  let state = initialState;
  let metaState = extractMetaSlice(initialState);
  let logsSlice = Array.isArray(initialState?.logs) ? initialState.logs : EMPTY_LOGS;
  const listeners = new Set();

  const notify = () => {
    for (const listener of listeners) {
      listener();
    }
  };

  return {
    getSnapshot: () => state,
    getMetaSnapshot: () => metaState,
    getLogsSnapshot: () => logsSlice,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    applyPayload: (payload) => {
      const prev = state;
      const next = applyRunStatePayload(state, payload);
      if (next !== state) {
        state = next;
        logsSlice = Array.isArray(next?.logs) ? next.logs : EMPTY_LOGS;
        // 日志增量未改变非日志元状态（runId / status / logsTruncated / hasLogs）时保持 metaState 引用不变
        if (payload && typeof payload === 'object' && payload.__delta === 'log' && metaState) {
          const nextHasLogs = logsSlice.length > 0;
          const nextRunId = next?.runId;
          const nextTruncated = Boolean(next?.logsTruncated);
          const prevHasLogs = Boolean(metaState.hasLogs);
          const prevTruncated = Boolean(metaState.logsTruncated);
          if (
            prev !== null &&
            nextHasLogs === prevHasLogs &&
            nextRunId === metaState.runId &&
            nextTruncated === prevTruncated
          ) {
            // 保持 metaState 引用不变，避免 ProgressView 随每批日志重渲染
          } else {
            metaState = extractMetaSlice(next);
          }
        } else {
          metaState = extractMetaSlice(next);
        }
        notify();
      }
      return state;
    },
    reset: (nextState = null) => {
      state = nextState;
      metaState = extractMetaSlice(nextState);
      logsSlice = Array.isArray(nextState?.logs) ? nextState.logs : EMPTY_LOGS;
      notify();
    },
  };
}

export const RunStateContext = createContext(null);

export function useRunStateStore() {
  return useContext(RunStateContext);
}

export function useRunStateSelector(selector) {
  const store = useContext(RunStateContext);
  return useSyncExternalStore(
    store ? store.subscribe : NOOP_SUBSCRIBE,
    () => selector(store ? store.getSnapshot() : null)
  );
}

export function useRunState() {
  return useRunStateSelector((s) => s);
}

export function useRunStateMeta() {
  const store = useContext(RunStateContext);
  return useSyncExternalStore(
    store ? store.subscribe : NOOP_SUBSCRIBE,
    () => (store ? store.getMetaSnapshot() : null)
  );
}

export function useRunLogs() {
  const store = useContext(RunStateContext);
  return useSyncExternalStore(
    store ? store.subscribe : NOOP_SUBSCRIBE,
    () => (store ? store.getLogsSnapshot() : EMPTY_LOGS)
  );
}
