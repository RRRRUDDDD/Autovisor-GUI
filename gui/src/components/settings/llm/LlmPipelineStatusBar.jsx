import { ArrowRight, Database } from 'lucide-react';
import { getLlmDisplayName } from '../../../lib/llmProviders';

export default function LlmPipelineStatusBar({
  llm,
  llmConfigured,
  bankConfigured,
  bankModeMeta,
  needsLlmForAssist,
}) {
  return (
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
          needsLlmForAssist
            ? 'bg-warning-container text-on-warning-container'
            : bankConfigured
              ? 'bg-secondary-container text-on-secondary-container'
              : 'bg-surface-container-high text-on-surface-variant'
        }`}
      >
        L2 第三方题库
        <span className="opacity-80">
          · {needsLlmForAssist ? '需配合大模型' : bankConfigured ? bankModeMeta.shortLabel : '未启用'}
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
  );
}
