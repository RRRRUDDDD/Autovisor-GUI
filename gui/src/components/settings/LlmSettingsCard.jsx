import { Bot } from 'lucide-react';
import {
  DEFAULT_QUESTION_BANK_MODE,
  DEFAULT_QUESTION_BANK_SCOPES,
  QUESTION_BANK_MODES,
  normalizeQuestionBankMode,
  normalizeQuestionBankScopes,
} from '../../lib/configModel';
import {
  inferLlmProvider,
  isLlmConfigured,
  isLocalLlmEndpoint,
} from '../../lib/llmProviders';
import LlmPipelineStatusBar from './llm/LlmPipelineStatusBar';
import LlmProviderSection from './llm/LlmProviderSection';
import QuestionBankSection from './llm/QuestionBankSection';
import QuestionCacheBar from './llm/QuestionCacheBar';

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
  const llmProviderId = llm.provider || inferLlmProvider(llm.apiBase, llm.apiFormat);
  const llmIsLocal = isLocalLlmEndpoint(llm);
  const llmConfigured = isLlmConfigured(llm);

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
              本地缓存、第三方题库与大模型协同作答（保存至 data/llm.json）
            </p>
          </div>
        </div>
      </div>

      <LlmPipelineStatusBar
        llm={llm}
        llmConfigured={llmConfigured}
        bankConfigured={bankConfigured}
        bankModeMeta={bankModeMeta}
        needsLlmForAssist={needsLlmForAssist}
      />

      <div className="space-y-4">
        <LlmProviderSection
          llm={llm}
          llmProviderId={llmProviderId}
          llmIsLocal={llmIsLocal}
          llmConfigured={llmConfigured}
          proxy={proxy}
          proxyValid={proxyValid}
          llmBaseValid={llmBaseValid}
          updateLlmField={updateLlmField}
          onNumberValidity={onNumberValidity}
          onTestLlmConnection={onTestLlmConnection}
          onFetchLlmModels={onFetchLlmModels}
        />

        <QuestionBankSection
          llm={llm}
          proxy={proxy}
          bankConfigured={bankConfigured}
          activeBankScopes={activeBankScopes}
          bankMode={bankMode}
          bankModeMeta={bankModeMeta}
          needsLlmForAssist={needsLlmForAssist}
          updateLlmField={updateLlmField}
          onTestQuestionBank={onTestQuestionBank}
        />

        <QuestionCacheBar
          taskRunning={taskRunning}
          onExportQuestionCache={onExportQuestionCache}
          onImportQuestionCache={onImportQuestionCache}
          onClearQuestionCache={onClearQuestionCache}
        />
      </div>
    </section>
  );
}
