import { useEffect, useMemo, useRef, useState } from 'react';
import { Eye, EyeOff, Loader2, PlugZap, Sparkles } from 'lucide-react';
import Button from '../../ui/Button';
import Input from '../../ui/Input';
import Label from '../../ui/Label';
import NumberInput from '../../ui/NumberInput';
import Select from '../../ui/Select';
import {
  LLM_API_FORMATS,
  LLM_PROVIDERS,
  LLM_PROVIDER_GROUPS,
  getLlmProvider,
} from '../../../lib/llmProviders';

export default function LlmProviderSection({
  llm,
  llmProviderId,
  llmIsLocal,
  llmConfigured,
  proxy,
  proxyValid,
  llmBaseValid,
  updateLlmField,
  onNumberValidity,
  onTestLlmConnection,
  onFetchLlmModels,
}) {
  const [showLlmApiKey, setShowLlmApiKey] = useState(false);
  const [testingLlm, setTestingLlm] = useState(false);
  const [llmTestResult, setLlmTestResult] = useState(null);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [fetchedModels, setFetchedModels] = useState([]);
  const [fetchModelsError, setFetchModelsError] = useState('');
  const mountedRef = useRef(true);
  const testSeqRef = useRef(0);
  const fetchModelsSeqRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const llmProviderMeta = useMemo(() => getLlmProvider(llmProviderId), [llmProviderId]);
  const llmFormatMeta = useMemo(
    () => LLM_API_FORMATS.find((f) => f.id === (llm.apiFormat || 'openai')) || LLM_API_FORMATS[0],
    [llm.apiFormat]
  );
  const shouldAutoOpenLlmAdvanced =
    llmProviderId === 'custom' || llm.apiFormat === 'azure' || !llmBaseValid;

  const llmModelChoices = useMemo(() => {
    const seen = new Set();
    const list = [];
    for (const m of fetchedModels) {
      const cleaned = String(m || '').trim();
      if (cleaned && !seen.has(cleaned)) {
        seen.add(cleaned);
        list.push(cleaned);
      }
    }
    return list.slice(0, 24);
  }, [fetchedModels]);

  const handleLlmPatch = (patch) => {
    testSeqRef.current += 1;
    fetchModelsSeqRef.current += 1;
    setLlmTestResult(null);
    setFetchModelsError('');
    updateLlmField(patch);
  };

  const handleSelectLlmProvider = (providerId) => {
    const preset = getLlmProvider(providerId);
    testSeqRef.current += 1;
    fetchModelsSeqRef.current += 1;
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

  const handleTestLlmConnection = async () => {
    if (!onTestLlmConnection) return;
    const seq = ++testSeqRef.current;
    setTestingLlm(true);
    setLlmTestResult(null);
    try {
      const message = await onTestLlmConnection({
        llm,
        proxy: proxy || '',
      });
      if (!mountedRef.current || testSeqRef.current !== seq) return;
      setLlmTestResult({ type: 'success', message: message || '大模型连接测试成功' });
    } catch (err) {
      if (!mountedRef.current || testSeqRef.current !== seq) return;
      setLlmTestResult({
        type: 'error',
        message: err?.message || String(err) || '大模型连接测试失败',
      });
    } finally {
      if (mountedRef.current && testSeqRef.current === seq) {
        setTestingLlm(false);
      }
    }
  };

  const handleFetchLlmModels = async () => {
    if (!onFetchLlmModels) return;
    const seq = ++fetchModelsSeqRef.current;
    setFetchingModels(true);
    setFetchModelsError('');
    try {
      const models = await onFetchLlmModels({
        llm,
        proxy: proxy || '',
      });
      if (!mountedRef.current || fetchModelsSeqRef.current !== seq) return;
      if (Array.isArray(models) && models.length > 0) {
        setFetchedModels(models);
      } else {
        setFetchModelsError('接口未返回模型列表，请手动输入模型名称');
      }
    } catch (err) {
      if (!mountedRef.current || fetchModelsSeqRef.current !== seq) return;
      setFetchModelsError(err?.message || String(err) || '拉取模型列表失败');
    } finally {
      if (mountedRef.current && fetchModelsSeqRef.current === seq) {
        setFetchingModels(false);
      }
    }
  };

  return (
    <>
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
                  ? '本机 Ollama / LM Studio 可留空'
                  : `留空则不调用大模型（${llmProviderMeta?.keyPlaceholder || 'sk-...'}）`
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

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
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
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="llmVisionModel">视觉模型（图片题，可选）</Label>
          <Input
            id="llmVisionModel"
            value={llm.visionModel || ''}
            onChange={(e) => handleLlmPatch({ visionModel: e.target.value })}
            placeholder="留空跳过图片题，如 gpt-4o / glm-4v-plus"
            className="font-mono text-xs"
          />
        </div>
      </div>

      {llmModelChoices.length > 0 && (
        <div className="flex max-h-20 flex-wrap gap-1.5 overflow-y-auto">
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

      <div className="flex flex-wrap items-center gap-3">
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

      <details className="m3-disclosure" open={shouldAutoOpenLlmAdvanced || undefined}>
        <summary>
          <span>高级设置</span>
          <span className="ml-auto font-mono text-[11px] font-normal text-on-surface-variant">
            {llmFormatMeta.label} · {llm.streamTimeout ?? 120}s
          </span>
        </summary>
        <div className="space-y-3 px-4 pb-4 pt-1">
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
              {!llmBaseValid && (
                <p role="alert" className="text-xs text-error">
                  API Base 必须以 http:// 或 https:// 开头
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
            </div>
          </div>

          {(llm.apiFormat === 'azure' || Boolean(llm.apiVersion)) && (
            <div className="space-y-1.5">
              <Label htmlFor="llmApiVersion">
                API Version{llm.apiFormat === 'azure' ? '（Azure 必填）' : '（可选）'}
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
        </div>
      </details>
    </>
  );
}
