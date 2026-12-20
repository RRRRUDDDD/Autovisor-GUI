import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { tauriApi } from '../lib/tauriApi';
import {
  configSnapshot,
  defaultConfig,
  isValidLlmApiBase,
  isValidProxyUrl,
  normalizeConfig,
} from '../lib/configModel';

const AUTO_SAVE_DELAY_MS = 250;

export function useAutoSaveConfig({ mountedRef }) {
  const [config, setConfigState] = useState(defaultConfig);
  const [editRev, setEditRev] = useState(0);
  const [savedRev, setSavedRev] = useState(0);
  const [savedSnapshot, setSavedSnapshot] = useState(null);
  const [saving, setSaving] = useState(false);
  const [saveStatus, setSaveStatus] = useState(null);
  const [settingsFieldsValid, setSettingsFieldsValid] = useState(true);

  const latestConfigRef = useRef(config);
  latestConfigRef.current = config;
  const editRevRef = useRef(editRev);
  editRevRef.current = editRev;
  const savedSnapshotRef = useRef(savedSnapshot);
  savedSnapshotRef.current = savedSnapshot;
  const settingsFieldsValidRef = useRef(settingsFieldsValid);
  settingsFieldsValidRef.current = settingsFieldsValid;
  const autoSaveTimerRef = useRef(null);
  const savePromiseRef = useRef(null);

  useEffect(() => {
    return () => {
      if (autoSaveTimerRef.current) {
        clearTimeout(autoSaveTimerRef.current);
        autoSaveTimerRef.current = null;
      }
    };
  }, []);

  const setConfig = useCallback((updater) => {
    const nextRev = editRevRef.current + 1;
    editRevRef.current = nextRev;
    setEditRev(nextRev);
    setConfigState((prev) => {
      const next = typeof updater === 'function' ? updater(prev) : updater;
      latestConfigRef.current = next;
      return next;
    });
  }, []);

  const applyBackendConfig = useCallback((nextConfig) => {
    if (autoSaveTimerRef.current) {
      clearTimeout(autoSaveTimerRef.current);
      autoSaveTimerRef.current = null;
    }
    const normalized = normalizeConfig(nextConfig);
    const snap = configSnapshot(normalized);
    const nextRev = editRevRef.current + 1;
    editRevRef.current = nextRev;
    latestConfigRef.current = normalized;
    savedSnapshotRef.current = snap;
    setConfigState(normalized);
    setEditRev(nextRev);
    setSavedRev(nextRev);
    setSavedSnapshot(snap);
    return normalized;
  }, []);

  const dirty = savedSnapshot !== null && editRev !== savedRev;
  const visibleSaveStatus =
    saveStatus && saveStatus.rev === editRev ? saveStatus : null;
  const saveFailedForCurrentRev =
    saveStatus?.type === 'error' && saveStatus.rev === editRev;
  const configValidForSave = useMemo(
    () =>
      settingsFieldsValid &&
      isValidProxyUrl(config.proxy) &&
      isValidLlmApiBase(config.llm?.apiBase),
    [settingsFieldsValid, config.proxy, config.llm?.apiBase]
  );

  const persistConfigNow = useCallback(
    async ({ force = false } = {}) => {
      if (autoSaveTimerRef.current) {
        clearTimeout(autoSaveTimerRef.current);
        autoSaveTimerRef.current = null;
      }

      if (savePromiseRef.current) {
        try {
          await savePromiseRef.current;
        } catch {
          // Error state is handled by the active save run.
        }
      }

      const runLoop = async () => {
        let forceFirst = force;
        while (mountedRef.current) {
          const revAtStart = editRevRef.current;
          const target = latestConfigRef.current;
          const normalized = normalizeConfig(target);
          const snap = configSnapshot(normalized);

          if (!forceFirst && savedSnapshotRef.current === snap) {
            if (mountedRef.current) {
              setSavedRev(revAtStart);
            }
            return true;
          }
          if (
            !settingsFieldsValidRef.current ||
            !isValidProxyUrl(target.proxy) ||
            !isValidLlmApiBase(target.llm?.apiBase)
          ) {
            return false;
          }

          forceFirst = false;
          setSaving(true);
          setSaveStatus((prev) => (prev?.type === 'error' ? null : prev));
          try {
            await tauriApi.saveConfig(normalized);
            if (!mountedRef.current) return true;
            savedSnapshotRef.current = snap;
            setSavedSnapshot(snap);
            setSavedRev(revAtStart);
            setSaveStatus({ type: 'success', message: '配置已自动保存', rev: revAtStart });
            if (editRevRef.current === revAtStart) {
              return true;
            }
            if (configSnapshot(latestConfigRef.current) === snap) {
              setSavedRev(editRevRef.current);
              setSaveStatus({
                type: 'success',
                message: '配置已自动保存',
                rev: editRevRef.current,
              });
              return true;
            }
          } catch (err) {
            if (!mountedRef.current) return false;
            setSaveStatus({
              type: 'error',
              message: err?.message || String(err) || '自动保存配置失败，请检查文件权限',
              rev: revAtStart,
            });
            return false;
          } finally {
            if (mountedRef.current) {
              setSaving(false);
            }
          }
        }
        return true;
      };

      const promise = runLoop();
      savePromiseRef.current = promise;
      try {
        return await promise;
      } finally {
        if (savePromiseRef.current === promise) {
          savePromiseRef.current = null;
        }
      }
    },
    [mountedRef]
  );

  const handleRetrySave = useCallback(
    () => persistConfigNow({ force: true }),
    [persistConfigNow]
  );

  useEffect(() => {
    if (autoSaveTimerRef.current) {
      clearTimeout(autoSaveTimerRef.current);
      autoSaveTimerRef.current = null;
    }
    if (!dirty || !configValidForSave || saveFailedForCurrentRev) {
      return undefined;
    }
    autoSaveTimerRef.current = setTimeout(() => {
      autoSaveTimerRef.current = null;
      void persistConfigNow();
    }, AUTO_SAVE_DELAY_MS);
    return () => {
      if (autoSaveTimerRef.current) {
        clearTimeout(autoSaveTimerRef.current);
        autoSaveTimerRef.current = null;
      }
    };
  }, [editRev, dirty, configValidForSave, saveFailedForCurrentRev, persistConfigNow]);

  return {
    config,
    setConfig,
    latestConfigRef,
    saving,
    saveStatus,
    setSaveStatus,
    dirty,
    visibleSaveStatus,
    configValidForSave,
    setSettingsFieldsValid,
    applyBackendConfig,
    persistConfigNow,
    handleRetrySave,
  };
}
