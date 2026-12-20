import { memo, useCallback, useEffect, useState } from 'react';
import { AlertCircle, Bell, Bot, Cpu, Globe, Loader2, RefreshCw } from 'lucide-react';
import Button from './ui/Button';
import AnswerEnhancementCard from './settings/AnswerEnhancementCard';
import LlmSettingsCard from './settings/LlmSettingsCard';
import WindowBehaviorCard from './settings/WindowBehaviorCard';
import BrowserNetworkCard from './settings/BrowserNetworkCard';
import NotificationCard from './settings/NotificationCard';
import CookieCredentialCard from './settings/CookieCredentialCard';
import LogHistoryCard from './settings/LogHistoryCard';
import RuntimeEnvCard from './settings/RuntimeEnvCard';
import {
  defaultLlmConfig,
  isValidLlmApiBase,
  isValidProxyUrl,
} from '../lib/configModel';

const SETTINGS_TABS = [
  { id: 'ai', label: '答题与 AI', icon: Bot },
  { id: 'browser', label: '浏览器与窗口', icon: Globe },
  { id: 'account', label: '通知与账号', icon: Bell },
  { id: 'system', label: '日志与系统', icon: Cpu },
];

const AI_NUMBER_FIELDS = new Set([
  'llmStreamTimeout',
  'llmStreamIdleTimeout',
  'homeworkThreshold',
  'homeworkMaxRedo',
  'masteryTarget',
]);

const SYSTEM_NUMBER_FIELDS = new Set([
  'logMaxSizeMb',
  'logRetentionDays',
  'logMaxFiles',
  'logCompressAfterDays',
]);

const SettingsView = ({
  config,
  onChangeConfig,
  runtime,
  saving,
  saveStatus,
  onRetrySave,
  onValidityChange,
  taskRunning = false,
  onSelectBrowser,
  onRedetectBrowsers,
  onPickBrowserExe,
  onCheckBrowser,
  onRestartBackend,
  restartingBackend = false,
  onTestNotification,
  onTestLlmConnection,
  onFetchLlmModels,
  onTestQuestionBank,
  onExportQuestionCache,
  onImportQuestionCache,
  onClearQuestionCache,
  onImportCookies,
  onClearCookies,
  onOpenPath,
  onOpenUrl,
  onListLogFiles,
  onReadLogFile,
  onChangeCloseBehavior,
  onToggleDebugLog,
  onCheckUpdate,
  checkingUpdate = false,
  updateInfo = null,
  updateError = '',
}) => {
  const [section, setSection] = useState('ai');
  const [invalidNumberFields, setInvalidNumberFields] = useState({});

  const handleNumberValidity = useCallback((field, valid) => {
    setInvalidNumberFields((prev) => {
      const nextInvalid = !valid;
      if (Boolean(prev[field]) === nextInvalid) return prev;
      const next = { ...prev };
      if (nextInvalid) next[field] = true;
      else delete next[field];
      return next;
    });
  }, []);

  const detectedBrowsers = runtime?.detectedBrowsers || [];
  const proxyValid = isValidProxyUrl(config.proxy);
  const llm = config.llm || defaultLlmConfig();
  const llmBaseValid = isValidLlmApiBase(llm.apiBase);
  const invalidKeys = Object.keys(invalidNumberFields);
  const hasInvalidNumbers = invalidKeys.length > 0;
  const hasInvalidFields = !proxyValid || !llmBaseValid || hasInvalidNumbers;

  const tabErrors = {
    ai: !llmBaseValid || invalidKeys.some((k) => AI_NUMBER_FIELDS.has(k)),
    browser: !proxyValid,
    account: false,
    system: invalidKeys.some((k) => SYSTEM_NUMBER_FIELDS.has(k)),
  };

  useEffect(() => {
    onValidityChange?.(!hasInvalidNumbers);
    return () => onValidityChange?.(true);
  }, [hasInvalidNumbers, onValidityChange]);

  const isWindows = !runtime?.platform || runtime.platform === 'windows';
  const closeBehavior = runtime?.closeBehavior || 'ask';

  const updateField = useCallback(
    (patch) => {
      onChangeConfig((prev) => ({ ...prev, ...patch }));
    },
    [onChangeConfig]
  );

  const updateLlmField = useCallback(
    (patch) => {
      onChangeConfig((prev) => ({
        ...prev,
        llm: { ...(prev.llm || defaultLlmConfig()), ...patch },
      }));
    },
    [onChangeConfig]
  );

  return (
    <div className="space-y-5 pb-6 animate-stagger-up">
      <div
        role="tablist"
        aria-label="设置分类"
        className="flex flex-wrap items-center gap-1.5 rounded-[20px] bg-surface-container-low p-1.5"
      >
        {SETTINGS_TABS.map((tab) => {
          const Icon = tab.icon;
          const active = section === tab.id;
          const hasErr = tabErrors[tab.id];
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setSection(tab.id)}
              className={`relative inline-flex flex-1 items-center justify-center gap-1.5 rounded-2xl px-3.5 py-2 text-xs font-medium whitespace-nowrap transition-colors duration-150 ease-m3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary sm:flex-none sm:text-[13px] ${
                active
                  ? 'bg-secondary-container text-on-secondary-container'
                  : 'text-on-surface-variant hover:bg-on-surface/[0.06] hover:text-on-surface'
              }`}
            >
              <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{tab.label}</span>
              {hasErr && (
                <span
                  aria-label="存在无效配置"
                  className="h-2 w-2 rounded-full bg-error"
                />
              )}
            </button>
          );
        })}
      </div>

      {(saveStatus?.type === 'error' || hasInvalidFields) && (
        <div
          role="alert"
          className={`flex flex-wrap items-center justify-between gap-3 rounded-2xl px-5 py-3.5 text-sm animate-fade-in ${
            saveStatus?.type === 'error'
              ? 'bg-error-container text-on-error-container'
              : 'bg-warning-container text-on-warning-container'
          }`}
        >
          <span className="flex items-center gap-2 font-medium">
            <AlertCircle className="h-4 w-4 shrink-0" />
            {saveStatus?.type === 'error'
              ? saveStatus.message
              : '当前存在格式无效的配置项，修正后将自动保存'}
          </span>
          {saveStatus?.type === 'error' && onRetrySave && (
            <Button
              size="sm"
              onClick={onRetrySave}
              disabled={saving || hasInvalidFields}
            >
              {saving ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {saving ? '重试中...' : '重试保存'}
            </Button>
          )}
        </div>
      )}

      {section === 'ai' && (
        <div role="tabpanel" aria-label="答题与 AI" className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <LlmSettingsCard
            llm={llm}
            proxy={config.proxy}
            proxyValid={proxyValid}
            llmBaseValid={llmBaseValid}
            taskRunning={taskRunning}
            updateLlmField={updateLlmField}
            onNumberValidity={handleNumberValidity}
            onTestLlmConnection={onTestLlmConnection}
            onFetchLlmModels={onFetchLlmModels}
            onTestQuestionBank={onTestQuestionBank}
            onExportQuestionCache={onExportQuestionCache}
            onImportQuestionCache={onImportQuestionCache}
            onClearQuestionCache={onClearQuestionCache}
          />

          <AnswerEnhancementCard
            config={config}
            llm={llm}
            updateField={updateField}
            updateLlmField={updateLlmField}
            onNumberValidity={handleNumberValidity}
          />
        </div>
      )}

      {section === 'browser' && (
        <div
          role="tabpanel"
          aria-label="浏览器与窗口"
          className="grid grid-cols-1 gap-5 lg:grid-cols-2 lg:items-start"
        >
          <BrowserNetworkCard
            config={config}
            detectedBrowsers={detectedBrowsers}
            proxyValid={proxyValid}
            taskRunning={taskRunning}
            updateField={updateField}
            onSelectBrowser={onSelectBrowser}
            onRedetectBrowsers={onRedetectBrowsers}
            onPickBrowserExe={onPickBrowserExe}
            onCheckBrowser={onCheckBrowser}
          />

          <WindowBehaviorCard
            closeBehavior={closeBehavior}
            onChangeCloseBehavior={onChangeCloseBehavior}
            config={config}
            onUpdateConfig={updateField}
            isWindows={isWindows}
          />
        </div>
      )}

      {section === 'account' && (
        <div role="tabpanel" aria-label="通知与账号" className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <NotificationCard
            config={config}
            isWindows={isWindows}
            proxyValid={proxyValid}
            updateField={updateField}
            onTestNotification={onTestNotification}
          />

          <CookieCredentialCard
            config={config}
            runtime={runtime}
            taskRunning={taskRunning}
            updateField={updateField}
            onImportCookies={onImportCookies}
            onClearCookies={onClearCookies}
          />
        </div>
      )}

      {section === 'system' && (
        <div role="tabpanel" aria-label="日志与系统" className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <RuntimeEnvCard
            runtime={runtime}
            taskRunning={taskRunning}
            restartingBackend={restartingBackend}
            checkingUpdate={checkingUpdate}
            updateInfo={updateInfo}
            updateError={updateError}
            onCheckUpdate={onCheckUpdate}
            onRestartBackend={onRestartBackend}
            onOpenPath={onOpenPath}
            onOpenUrl={onOpenUrl}
          />

          <LogHistoryCard
            config={config}
            logsDir={runtime?.logsDir}
            updateField={updateField}
            onNumberValidity={handleNumberValidity}
            onToggleDebugLog={onToggleDebugLog}
            onListLogFiles={onListLogFiles}
            onReadLogFile={onReadLogFile}
            onOpenPath={onOpenPath}
          />
        </div>
      )}
    </div>
  );
};

export default memo(SettingsView);
