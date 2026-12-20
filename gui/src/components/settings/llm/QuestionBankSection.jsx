import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Check, Loader2, PlugZap } from 'lucide-react';
import Button from '../../ui/Button';
import Input from '../../ui/Input';
import Label from '../../ui/Label';
import {
  QUESTION_BANK_MODES,
  QUESTION_BANK_SCOPES,
  normalizeQuestionBankScopes,
} from '../../../lib/configModel';

export default function QuestionBankSection({
  llm,
  proxy,
  bankConfigured,
  activeBankScopes,
  bankMode,
  bankModeMeta,
  needsLlmForAssist,
  updateLlmField,
  onTestQuestionBank,
}) {
  const [testingBank, setTestingBank] = useState(false);
  const [bankResult, setBankResult] = useState(null);
  const mountedRef = useRef(true);
  const bankReqSeqRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const toggleBankScope = (scopeValue) => {
    const next = activeBankScopes.includes(scopeValue)
      ? activeBankScopes.filter((item) => item !== scopeValue)
      : normalizeQuestionBankScopes([...activeBankScopes, scopeValue]);
    updateLlmField({ questionBankScopes: next });
  };

  const handleTestQuestionBank = async () => {
    if (!onTestQuestionBank) return;
    const seq = ++bankReqSeqRef.current;
    setTestingBank(true);
    setBankResult(null);
    try {
      const message = await onTestQuestionBank({
        token: llm.questionBankToken || '',
        url: llm.questionBankUrl || '',
        proxy: proxy || '',
      });
      if (!mountedRef.current || bankReqSeqRef.current !== seq) return;
      setBankResult({ type: 'success', message: message || '题库连接正常' });
    } catch (err) {
      if (!mountedRef.current || bankReqSeqRef.current !== seq) return;
      setBankResult({
        type: 'error',
        message: err?.message || String(err) || '题库连通性测试失败',
      });
    } finally {
      if (mountedRef.current && bankReqSeqRef.current === seq) {
        setTestingBank(false);
      }
    }
  };

  return (
    <details className="m3-disclosure" open={bankConfigured || undefined}>
      <summary>
        <span>第三方题库协同（可选）</span>
        <span className="ml-auto text-[11px] font-normal text-on-surface-variant">
          {bankConfigured ? bankModeMeta.shortLabel : '未启用'}
        </span>
      </summary>
      <div className="space-y-3 px-4 pb-4 pt-1">
        {needsLlmForAssist && (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-warning-container/70 px-3.5 py-2.5 text-xs text-on-warning-container"
          >
            <span className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
              当前为「题库辅助大模型」模式但尚未配置大模型，请配置大模型或切换为「题库优先直出」。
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
          <Label>协作模式</Label>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {QUESTION_BANK_MODES.map((item) => {
              const active = bankMode === item.value;
              return (
                <button
                  key={item.value}
                  type="button"
                  aria-pressed={active}
                  onClick={() => updateLlmField({ questionBankMode: item.value })}
                  className={`flex flex-col items-start gap-0.5 rounded-2xl border px-3.5 py-2 text-left transition-colors ease-m3 ${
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

        <div className="space-y-1.5">
          <Label>外部题库生效范围</Label>
          <div className="flex flex-wrap gap-1.5">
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

        <div className="flex flex-wrap items-center gap-3">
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
    </details>
  );
}
