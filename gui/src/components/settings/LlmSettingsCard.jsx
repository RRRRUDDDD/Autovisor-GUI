import { useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Bot,
  Check,
  Database,
  Download,
  Eye,
  EyeOff,
  Loader2,
  PlugZap,
  RefreshCw,
  Sparkles,
  Trash2,
} from 'lucide-react';
import Button from '../ui/Button';
import Input from '../ui/Input';
import Label from '../ui/Label';
import NumberInput from '../ui/NumberInput';
import Select from '../ui/Select';
import Switch from '../ui/Switch';
import {
  DEFAULT_QUESTION_BANK_MODE,
  DEFAULT_QUESTION_BANK_SCOPES,
  QUESTION_BANK_MODES,
  QUESTION_BANK_SCOPES,
  normalizeQuestionBankMode,
  normalizeQuestionBankScopes,
} from '../../lib/configModel';
import {
  LLM_API_FORMATS,
  LLM_PROVIDERS,
  LLM_PROVIDER_GROUPS,
  getLlmDisplayName,
  getLlmProvider,
  inferLlmProvider,
  isLlmConfigured,
  isLocalLlmEndpoint,
} from '../../lib/llmProviders';

export default function LlmSettingsCard({
  llm,
  proxy,
  proxyValid,
  llmBaseValid,
  taskRunning = false,
  updateLlmField,
  onNumberValidity,
  onTestLlmConnection,
  onFetchLlmModels,
  onTestQuestionBank,
  onExportQuestionCache,
  onImportQuestionCache,
  onClearQuestionCache,
}) {
  const [showLlmApiKey, setShowLlmApiKey] = useState(false);
  const [testingLlm, setTestingLlm] = useState(false);
  const [llmTestResult, setLlmTestResult] = useState(null);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [fetchedModels, setFetchedModels] = useState([]);
  const [fetchModelsError, setFetchModelsError] = useState('');

  const [testingBank, setTestingBank] = useState(false);
  const [bankResult, setBankResult] = useState(null);
  const [cacheBusy, setCacheBusy] = useState(false);
  const [cacheResult, setCacheResult] = useState(null);
  const [confirmClearCache, setConfirmClearCache] = useState(false);

  const llmProviderId = llm.provider || inferLlmProvider(llm.apiBase, llm.apiFormat);
  const llmProviderMeta = useMemo(() => getLlmProvider(llmProviderId), [llmProviderId]);
  const llmFormatMeta = useMemo(
    () => LLM_API_FORMATS.find((f) => f.id === (llm.apiFormat || 'openai')) || LLM_API_FORMATS[0],
    [llm.apiFormat]
  );
  const llmIsLocal = isLocalLlmEndpoint(llm);
  const llmConfigured = isLlmConfigured(llm);
  const visionReady = Boolean(String(llm.visionModel || '').trim());

  const bankConfigured = Boolean(String(llm.questionBankToken || '').trim());
  const activeBankScopes = normalizeQuestionBankScopes(
    llm.questionBankScopes ?? DEFAULT_QUESTION_BANK_SCOPES
  );
  const bankMode = normalizeQuestionBankMode(
    llm.questionBankMode ?? DEFAULT_QUESTION_BANK_MODE
  );
  const bankModeMeta =
    QUESTION_BANK_MODES.find((item) => item.value === bankMode) || QUESTION_BANK_MODES[0];
  const needsLlmForAssist = bankConfigured && !llmConfigured && bankMode === 'assist';

  const statusBadge = useMemo(() => {
    const submitLabel = llm.autoSubmit ? '自动提交' : '仅填答';
    if (llmConfigured) {
      const parts = [getLlmDisplayName(llm)];
      if (bankConfigured) {
        parts.push(bankModeMeta.shortLabel);
      }
      if (visionReady) {
        parts.push('图片题');
      }
      parts.push(submitLabel);
      return {
        tone: 'bg-primary-container text-on-primary-container',
        text: parts.join(' · '),
      };
    }
    if (bankConfigured) {
      if (bankMode === 'direct_first') {
        return {
          tone: 'bg-tertiary-container text-on-tertiary-container',
          text: `仅第三方题库（直出） · ${submitLabel}`,
        };
      }
      return {
        tone: 'bg-warning-container text-on-warning-container',
        text: '题库需配合大模型',
      };
    }
    return {
      tone: 'bg-surface-container-high text-on-surface-variant',
      text: '未配置',
    };
  }, [llm, llmConfigured, bankConfigured, bankMode, bankModeMeta.shortLabel, visionReady]);

  const llmModelChoices = useMemo(() => {
    const seen = new Set();
    const list = [];
    for (const m of [...fetchedModels, ...(llmProviderMeta?.models || [])]) {
      const cleaned = String(m || '').trim();
      if (cleaned && !seen.has(cleaned)) {
        seen.add(cleaned);
        list.push(cleaned);
      }
    }
    return list.slice(0, 24);
  }, [fetchedModels, llmProviderMeta]);

  const handleLlmPatch = (patch) => {
    setLlmTestResult(null);
    setFetchModelsError('');
    updateLlmField(patch);
  };

  const handleSelectLlmProvider = (providerId) => {
    const preset = getLlmProvider(providerId);
    setLlmTestResult(null);
    setFetchedModels([]);
    setFetchModelsError('');
    if (!preset || preset.id === 'custom') {
      handleLlmPatch({ provider: 'custom' });
      return;
    }
    const patch = {
      provider: preset.id,
      apiFormat: preset.apiFormat,
      apiVersion: preset.apiVersion || '',
    };
    if (preset.apiBase) {
      patch.apiBase = preset.apiBase;
    }
    if (preset.models?.length) {
      patch.model = preset.models[0];
    }
    handleLlmPatch(patch);
  };

  const toggleBankScope = (scopeValue) => {
    const next = activeBankScopes.includes(scopeValue)
      ? activeBankScopes.filter((item) => item !== scopeValue)
      : normalizeQuestionBankScopes([...activeBankScopes, scopeValue]);
    updateLlmField({ questionBankScopes: next });
  };

  const handleTestLlmConnection = async () => {
    if (!onTestLlmConnection) return;
    setTestingLlm(true);
    setLlmTestResult(null);
    try {
      const message = await onTestLlmConnection({
        llm,
        proxy: proxy || '',
      });
      setLlmTestResult({ type: 'success', message: message || '大模型连接测试成功' });
    } catch (err) {
      setLlmTestResult({
        type: 'error',
        message: err?.message || String(err) || '大模型连接测试失败',
      });
    } finally {
      setTestingLlm(false);
    }
  };

  const handleFetchLlmModels = async () => {
    if (!onFetchLlmModels) return;
    setFetchingModels(true);
    setFetchModelsError('');
    try {
      const models = await onFetchLlmModels({
        llm,
        proxy: proxy || '',
      });
      if (Array.isArray(models) && models.length > 0) {
        setFetchedModels(models);
      } else {
        setFetchModelsError('接口未返回模型列表，请手动输入模型名称');
      }
    } catch (err) {
      setFetchModelsError(err?.message || String(err) || '拉取模型列表失败');
    } finally {
      setFetchingModels(false);
    }
  };

  const handleTestQuestionBank = async () => {
    if (!onTestQuestionBank) return;
    setTestingBank(true);
    setBankResult(null);
    try {
      const message = await onTestQuestionBank({
        token: llm.questionBankToken || '',
        url: llm.questionBankUrl || '',
        proxy: proxy || '',
      });
      setBankResult({ type: 'success', message: message || '题库连接正常' });
    } catch (err) {
      setBankResult({
        type: 'error',
        message: err?.message || String(err) || '题库连通性测试失败',
      });
    } finally {
      setTestingBank(false);
    }
  };

  const handleExportCache = async () => {
    if (!onExportQuestionCache) return;
    setCacheBusy(true);
    setConfirmClearCache(false);
    setCacheResult(null);
    try {
      const path = await onExportQuestionCache();
      setCacheResult(
        path
          ? { type: 'success', message: `题库缓存已导出到 ${path}` }
          : { type: 'info', message: '已取消导出' }
      );
    } catch (err) {
      setCacheResult({
        type: 'error',
        message: err?.message || String(err) || '导出题库缓存失败',
      });
    } finally {
      setCacheBusy(false);
    }
  };

  const handleImportCache = async () => {
    if (!onImportQuestionCache) return;
    setCacheBusy(true);
    setConfirmClearCache(false);
    setCacheResult(null);
    try {
      const result = await onImportQuestionCache();
      if (!result) {
        setCacheResult({ type: 'info', message: '已取消导入' });
      } else {
        const zhidao = result.zhidao_questions ?? result.zhidaoQuestions;
        const ai = result.ai_questions ?? result.aiQuestions;
        const parts = [
          zhidao != null ? `知到题 ${zhidao} 条` : '',
          ai != null ? `AI 题 ${ai} 条` : '',
        ].filter(Boolean);
        setCacheResult({
          type: 'success',
          message: parts.length ? `题库缓存导入完成：${parts.join('，')}` : '题库缓存导入完成',
        });
      }
    } catch (err) {
      setCacheResult({
        type: 'error',
        message: err?.message || String(err) || '导入题库缓存失败',
      });
    } finally {
      setCacheBusy(false);
    }
  };

  const handleClearCache = async () => {
    if (!onClearQuestionCache) return;
    setCacheBusy(true);
    setConfirmClearCache(false);
    setCacheResult(null);
    try {
      const result = await onClearQuestionCache();
      const zhidao = Number(result?.zhidao_questions || 0);
      const ai = Number(result?.ai_questions || 0);
      const jsonFiles = Number(result?.json_files || 0);
      const parts = [
        zhidao > 0 ? `知到题 ${zhidao} 条` : '',
        ai > 0 ? `AI 题 ${ai} 条` : '',
        jsonFiles > 0 ? `快照文件 ${jsonFiles} 个` : '',
      ].filter(Boolean);
      setCacheResult(
        parts.length
          ? { type: 'success', message: `题库缓存已清理：${parts.join('，')}` }
          : { type: 'info', message: '题库缓存已为空，无需清理' }
      );
    } catch (err) {
      setCacheResult({
        type: 'error',
        message: err?.message || String(err) || '清理题库缓存失败',
      });
    } finally {
      setCacheBusy(false);
    }
  };

  return (
    <section className="flex flex-col rounded-[24px] bg-surface-container-low p-6 lg:col-span-2">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-primary-container text-on-primary-container">
            <Bot className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-on-surface">智能答题引擎</h2>
            <p className="text-xs text-on-surface-variant">
              本地缓存、第三方题库与大模型统一协同作答，支持 DeepSeek / OpenAI / Claude / Gemini / 本地 Ollama 与 enncy 兼容题库（data/llm.json）
            </p>
          </div>
        </div>
        <span className={`shrink-0 rounded-full px-3 py-1 text-xs font-medium ${statusBadge.tone}`}>
          {statusBadge.text}
        </span>
      </div>

      <div
        aria-label="答题执行链路"
        className="mb-5 flex flex-wrap items-center gap-2 rounded-2xl bg-surface-container px-4 py-2.5 text-xs"
      >
        <span className="inline-flex items-center gap-1.5 rounded-full bg-surface-container-high px-2.5 py-1 font-medium text-on-surface">
          <Database className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
          L1 本地缓存
        </span>
        <ArrowRight className="h-3.5 w-3.5 text-on-surface-variant" aria-hidden="true" />
        <span
          className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-medium ${
            bankConfigured
              ? 'bg-secondary-container text-on-secondary-container'
              : 'bg-surface-container-high text-on-surface-variant'
          }`}
        >
          L2 第三方题库
          <span className="opacity-80">
            · {bankConfigured ? bankModeMeta.shortLabel : '未启用'}
          </span>
        </span>
        <ArrowRight className="h-3.5 w-3.5 text-on-surface-variant" aria-hidden="true" />
        <span
          className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-medium ${
            llmConfigured
              ? 'bg-primary-container text-on-primary-container'
              : 'bg-surface-container-high text-on-surface-variant'
          }`}
        >
          L3 大模型
          <span className="opacity-80">
            · {llmConfigured ? getLlmDisplayName(llm) : '未配置'}
          </span>
        </span>
      </div>

      <div className="space-y-5">
        <div className="space-y-4">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-on-surface-variant">
            大模型配置（L3 决策与视觉识别）
          </h3>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="llmProvider">模型服务商</Label>
              <Select
                id="llmProvider"
                value={llmProviderId}
                onChange={(e) => handleSelectLlmProvider(e.target.value)}
              >
                {LLM_PROVIDER_GROUPS.map((group) => (
                  <optgroup key={group.id} label={group.label}>
                    {LLM_PROVIDERS.filter((p) => p.group === group.id).map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="llmApiKey">
                {llmIsLocal ? 'API Key（本地模型可留空）' : 'API Key'}
              </Label>
              <div className="relative">
                <Input
                  id="llmApiKey"
                  type={showLlmApiKey ? 'text' : 'password'}
                  value={llm.apiKey || ''}
                  onChange={(e) => handleLlmPatch({ apiKey: e.target.value })}
                  placeholder={
                    llmIsLocal
                      ? '本机 Ollama / LM Studio 无需填写，若网关需鉴权可填'
                      : `留空则回退为默认跳过弹题逻辑（${llmProviderMeta?.keyPlaceholder || 'sk-...'}）`
                  }
                  className="pr-11 font-mono text-xs"
                />
                <button
                  type="button"
                  onClick={() => setShowLlmApiKey((s) => !s)}
                  aria-label={showLlmApiKey ? '隐藏大模型 API Key' : '显示大模型 API Key'}
                  className="absolute inset-y-0 right-0 flex w-11 items-center justify-center rounded-r-xl text-on-surface-variant hover:text-on-surface"
                >
                  {showLlmApiKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <Label htmlFor="llmModel">
                {llm.apiFormat === 'azure' ? '模型 / 部署名称 (Deployment)' : '模型名称'}
              </Label>
              {onFetchLlmModels && llm.apiFormat !== 'azure' && (
                <button
                  type="button"
                  onClick={handleFetchLlmModels}
                  disabled={
                    fetchingModels ||
                    !llmBaseValid ||
                    !proxyValid ||
                    (!llm.apiKey?.trim() && !llmIsLocal)
                  }
                  className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline disabled:pointer-events-none disabled:opacity-40"
                >
                  {fetchingModels ? (
                    <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                  ) : (
                    <Sparkles className="h-3 w-3" aria-hidden="true" />
                  )}
                  {fetchingModels ? '拉取中...' : '获取模型'}
                </button>
              )}
            </div>
            <Input
              id="llmModel"
              value={llm.model || ''}
              onChange={(e) => handleLlmPatch({ model: e.target.value })}
              placeholder={llmProviderMeta?.models?.[0] || '输入任意模型 ID'}
              className="font-mono text-xs"
            />
            {fetchModelsError && (
              <p role="alert" className="text-xs text-error">
                {fetchModelsError}
              </p>
            )}
            {llmModelChoices.length > 0 && (
              <div className="flex max-h-24 flex-wrap gap-1.5 overflow-y-auto pt-0.5">
                {llmModelChoices.map((modelName) => {
                  const active = (llm.model || '').trim() === modelName;
                  return (
                    <button
                      key={modelName}
                      type="button"
                      onClick={() => handleLlmPatch({ model: modelName })}
                      className={`rounded-full px-2.5 py-0.5 font-mono text-[11px] font-medium transition-colors ${
                        active
                          ? 'bg-secondary-container text-on-secondary-container'
                          : 'bg-surface-container-highest/70 text-on-surface-variant hover:bg-surface-container-highest'
                      }`}
                    >
                      {modelName}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          <div className="space-y-1.5">
            <Label htmlFor="llmVisionModel">视觉模型（图片题，可选）</Label>
            <Input
              id="llmVisionModel"
              value={llm.visionModel || ''}
              onChange={(e) => handleLlmPatch({ visionModel: e.target.value })}
              placeholder="如 gpt-4o、Qwen/Qwen2.5-VL-72B-Instruct、glm-4v-plus"
              className="font-mono text-xs"
            />
            <p className="text-[11px] text-on-surface-variant">
              作业/考试的题干与选项常为图片；填写支持读图的模型 ID 后会逐题截图作答，留空则跳过图片题
            </p>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="llmApiBase">API Base URL</Label>
              <Input
                id="llmApiBase"
                value={llm.apiBase || ''}
                onChange={(e) => handleLlmPatch({ apiBase: e.target.value })}
                placeholder={llmProviderMeta?.apiBase || 'https://api.openai.com/v1'}
                className="font-mono text-xs"
              />
              {!llmBaseValid ? (
                <p role="alert" className="text-xs text-error">
                  API Base 必须以 http:// 或 https:// 开头
                </p>
              ) : (
                <p className="text-[11px] text-on-surface-variant">
                  支持填写根地址或完整接口地址，支持任意 OneAPI / NewAPI 中转站
                </p>
              )}
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="llmApiFormat">接口协议</Label>
              <Select
                id="llmApiFormat"
                value={llm.apiFormat || 'openai'}
                onChange={(e) => {
                  const nextFormat = e.target.value;
                  handleLlmPatch({
                    apiFormat: nextFormat,
                    ...(nextFormat === 'azure' && !llm.apiVersion
                      ? { apiVersion: '2024-10-21' }
                      : {}),
                  });
                }}
              >
                {LLM_API_FORMATS.map((fmt) => (
                  <option key={fmt.id} value={fmt.id}>
                    {fmt.label}
                  </option>
                ))}
              </Select>
              <p className="text-[11px] text-on-surface-variant">{llmFormatMeta.hint}</p>
            </div>
          </div>

          {(llm.apiFormat === 'azure' || Boolean(llm.apiVersion)) && (
            <div className="space-y-1.5">
              <Label htmlFor="llmApiVersion">
                API Version
                {llm.apiFormat === 'azure' ? '（Azure 必填，如 2024-10-21）' : '（可选）'}
              </Label>
              <Input
                id="llmApiVersion"
                value={llm.apiVersion || ''}
                onChange={(e) => handleLlmPatch({ apiVersion: e.target.value })}
                placeholder={llm.apiFormat === 'azure' ? '2024-10-21' : '留空使用协议默认值'}
                className="font-mono text-xs sm:max-w-xs"
              />
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="llmStreamTimeout">流式总超时（秒）</Label>
              <NumberInput
                id="llmStreamTimeout"
                min={1}
                integer
                value={llm.streamTimeout ?? 120}
                onValueChange={(streamTimeout) => handleLlmPatch({ streamTimeout })}
                onValidityChange={(valid) => onNumberValidity('llmStreamTimeout', valid)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="llmStreamIdleTimeout">流式空闲超时（秒）</Label>
              <NumberInput
                id="llmStreamIdleTimeout"
                min={1}
                integer
                value={llm.streamIdleTimeout ?? 30}
                onValueChange={(streamIdleTimeout) => handleLlmPatch({ streamIdleTimeout })}
                onValidityChange={(valid) => onNumberValidity('llmStreamIdleTimeout', valid)}
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3 pt-1">
            <Button
              type="button"
              variant="tonal"
              size="sm"
              onClick={handleTestLlmConnection}
              disabled={testingLlm || !llmConfigured || !llmBaseValid || !proxyValid}
            >
              {testingLlm ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <PlugZap className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {testingLlm ? '测试中...' : '测试模型连接'}
            </Button>
            {llmTestResult && (
              <p
                role={llmTestResult.type === 'error' ? 'alert' : 'status'}
                className={`text-xs font-medium ${
                  llmTestResult.type === 'error' ? 'text-error' : 'text-success'
                }`}
              >
                {llmTestResult.message}
              </p>
            )}
          </div>
        </div>

        <div className="space-y-3 border-t border-outline-variant/60 pt-4">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-on-surface-variant">
            第三方题库协同（L2 题库增强 / 直出）
          </h3>

          <div className="space-y-1.5">
            <Label>题库与大模型协作模式</Label>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {QUESTION_BANK_MODES.map((item) => {
                const active = bankMode === item.value;
                return (
                  <button
                    key={item.value}
                    type="button"
                    aria-pressed={active}
                    onClick={() => updateLlmField({ questionBankMode: item.value })}
                    className={`flex flex-col items-start gap-1 rounded-2xl border px-3.5 py-2.5 text-left transition-colors ease-m3 ${
                      active
                        ? 'border-primary bg-primary-container/40 text-on-surface'
                        : 'border-outline/40 bg-transparent text-on-surface-variant hover:bg-on-surface/[0.04]'
                    }`}
                  >
                    <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-on-surface">
                      {active && <Check className="h-3.5 w-3.5 text-primary" strokeWidth={2.8} />}
                      {item.label}
                    </span>
                    <span className="text-[11px] leading-relaxed text-on-surface-variant">
                      {item.description}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {needsLlmForAssist && (
            <div
              role="status"
              className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-warning-container/70 px-3.5 py-2.5 text-xs text-on-warning-container"
            >
              <span className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
                当前为「题库辅助大模型」模式，但尚未配置大模型；知到作业/考试需配置大模型或切换为「题库优先直出」。
              </span>
              <Button
                type="button"
                variant="tonal"
                size="sm"
                onClick={() => updateLlmField({ questionBankMode: 'direct_first' })}
              >
                切换为题库优先直出
              </Button>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="llmQuestionBankToken">第三方题库 Token（可选）</Label>
              <Input
                id="llmQuestionBankToken"
                value={llm.questionBankToken || ''}
                onChange={(e) => updateLlmField({ questionBankToken: e.target.value })}
                placeholder="留空则不启用第三方题库"
                className="font-mono text-xs"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="llmQuestionBankUrl">题库查询地址</Label>
              <Input
                id="llmQuestionBankUrl"
                value={llm.questionBankUrl || ''}
                onChange={(e) => updateLlmField({ questionBankUrl: e.target.value })}
                placeholder="https://tk.enncy.cn/query"
                className="font-mono text-xs"
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <Label>外部题库生效范围</Label>
            <p className="text-[11px] leading-relaxed text-on-surface-variant">
              默认仅在知到考试与 AI 考试启用，避免可重做的平时作业或高频课中弹题消耗付费题库次数
            </p>
            <div className="flex flex-wrap gap-1.5 pt-0.5">
              {QUESTION_BANK_SCOPES.map((scope) => {
                const active = activeBankScopes.includes(scope.value);
                return (
                  <button
                    key={scope.value}
                    type="button"
                    aria-pressed={active}
                    onClick={() => toggleBankScope(scope.value)}
                    className={`inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-medium transition-colors ease-m3 ${
                      active
                        ? 'bg-secondary-container text-on-secondary-container'
                        : 'border border-outline/50 bg-transparent text-on-surface-variant hover:bg-on-surface/[0.06]'
                    }`}
                  >
                    {active && <Check className="h-3 w-3" strokeWidth={2.8} />}
                    {scope.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3 pt-1">
            <Button
              type="button"
              variant="tonal"
              size="sm"
              onClick={handleTestQuestionBank}
              disabled={testingBank || !bankConfigured}
            >
              {testingBank ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <PlugZap className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {testingBank ? '测试中...' : '测试题库连通性'}
            </Button>
            {bankResult && (
              <p
                role={bankResult.type === 'error' ? 'alert' : 'status'}
                className={`text-xs font-medium ${
                  bankResult.type === 'error'
                    ? 'text-error'
                    : bankResult.type === 'info'
                      ? 'text-on-surface-variant'
                      : 'text-success'
                }`}
              >
                {bankResult.message}
              </p>
            )}
          </div>
        </div>

        <div className="space-y-3 border-t border-outline-variant/60 pt-4">
          <div className="space-y-1">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-on-surface-variant">
              本地题库缓存（L1 零消耗复用）
            </h3>
            <p className="text-[11px] leading-relaxed text-on-surface-variant">
              自动沉淀本机验证通过的历史正确答案（data/questions_bank.db），再次遇到同题优先直接命中，不消耗大模型 Token 与第三方题库次数
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <Button
              type="button"
              variant="tonal"
              size="sm"
              onClick={handleExportCache}
              disabled={cacheBusy}
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              导出题库缓存
            </Button>
            <Button
              type="button"
              variant="tonal"
              size="sm"
              onClick={handleImportCache}
              disabled={cacheBusy || taskRunning}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              导入题库缓存
            </Button>
            {confirmClearCache ? (
              <>
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={handleClearCache}
                  disabled={cacheBusy || taskRunning}
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  确认清理缓存
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setConfirmClearCache(false)}
                  disabled={cacheBusy}
                >
                  取消
                </Button>
              </>
            ) : (
              <Button
                type="button"
                variant="destructive-tonal"
                size="sm"
                onClick={() => {
                  setCacheResult(null);
                  setConfirmClearCache(true);
                }}
                disabled={cacheBusy || taskRunning}
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                清理题库缓存
              </Button>
            )}
            {cacheResult && (
              <p
                role={cacheResult.type === 'error' ? 'alert' : 'status'}
                className={`text-xs font-medium ${
                  cacheResult.type === 'error'
                    ? 'text-error'
                    : cacheResult.type === 'info'
                      ? 'text-on-surface-variant'
                      : 'text-success'
                }`}
              >
                {cacheResult.message}
              </p>
            )}
          </div>
        </div>

        <div className="border-t border-outline-variant/60 pt-2">
          <Switch
            id="llmAutoSubmit"
            checked={Boolean(llm.autoSubmit)}
            onChange={(autoSubmit) => handleLlmPatch({ autoSubmit })}
            label="测验 / 作业自动提交"
            description="关闭时仅自动填写答案，方便你核对后手动提交（同时控制知到作业与正式考试交卷）"
          />
        </div>
      </div>
    </section>
  );
}
