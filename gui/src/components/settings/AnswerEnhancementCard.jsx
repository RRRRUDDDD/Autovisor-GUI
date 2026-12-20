import { Check, Sparkles } from 'lucide-react';
import Label from '../ui/Label';
import InfoHint from '../ui/InfoHint';
import NumberInput from '../ui/NumberInput';
import Switch from '../ui/Switch';

const MASTERY_PRESETS = [80, 90, 100];

export default function AnswerEnhancementCard({
  config,
  llm,
  updateField,
  updateLlmField,
  onNumberValidity,
}) {
  const showMasteryTarget = config.enableMastery !== false || config.enableExamApi !== false;

  return (
    <section className="flex flex-col rounded-[24px] bg-surface-container-low p-6 lg:col-span-2">
      <div className="mb-4 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-tertiary-container text-on-tertiary-container">
            <Sparkles className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-on-surface">课程作答策略</h2>
            <p className="text-xs text-on-surface-variant">
              控制自动交卷、作业达标重做、AI 智慧课掌握度目标及答题接口策略
            </p>
          </div>
        </div>
      </div>

      <div className="space-y-4">
        <div className="space-y-0.5">
          {updateLlmField && (
            <Switch
              id="llmAutoSubmit"
              checked={Boolean(llm?.autoSubmit)}
              onChange={(autoSubmit) => updateLlmField({ autoSubmit })}
              label="测验 / 作业自动提交"
              description="关闭时仅填答不交卷，方便人工核对（同时控制知到作业与正式考试交卷）"
            />
          )}
          <Switch
            id="enableMastery"
            checked={config.enableMastery !== false}
            onChange={(enableMastery) => updateField({ enableMastery })}
            label="AI 智慧课自动刷掌握度"
            description="视频刷完后自动刷知识点掌握度题目（仅对 AI 智慧课生效）"
          />
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <Label htmlFor="homeworkThreshold">作业达标得分率（%）</Label>
            <NumberInput
              id="homeworkThreshold"
              min={0}
              max={100}
              integer
              value={config.homeworkThreshold ?? 100}
              onValueChange={(homeworkThreshold) => updateField({ homeworkThreshold })}
              onValidityChange={(valid) => onNumberValidity('homeworkThreshold', valid)}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="homeworkMaxRedo">作业错题重做轮数</Label>
            <NumberInput
              id="homeworkMaxRedo"
              min={0}
              integer
              value={config.homeworkMaxRedo ?? 3}
              onValueChange={(homeworkMaxRedo) => updateField({ homeworkMaxRedo })}
              onValidityChange={(valid) => onNumberValidity('homeworkMaxRedo', valid)}
            />
          </div>
        </div>

        {showMasteryTarget && (
          <div className="space-y-2 rounded-2xl bg-surface-container px-4 py-3.5 animate-fade-in">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-1.5">
                <Label htmlFor="masteryTarget" className="text-on-surface">
                  掌握度目标（%）
                </Label>
                <InfoHint
                  label="掌握度目标说明"
                  text="目标越高越严格：设 100 时，平台给 96/97 分的知识点也会被算作未达标、反复重刷；设 96 可以让这类知识点算达标。App 里的「熟练度」是平台聚合值，是否完成以 App 为准。"
                />
              </div>
              <span className="rounded-full bg-tertiary-container px-2.5 py-0.5 font-mono text-xs font-semibold text-on-tertiary-container tnum">
                {Math.round(Number(config.masteryTarget) || 100)}%
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <NumberInput
                id="masteryTarget"
                min={1}
                max={100}
                step="5"
                value={config.masteryTarget ?? 100}
                onValueChange={(masteryTarget) => updateField({ masteryTarget })}
                onValidityChange={(valid) => onNumberValidity('masteryTarget', valid)}
                className="h-9 w-36"
              />
              <div className="flex flex-wrap gap-1.5">
                {MASTERY_PRESETS.map((pct) => {
                  const active = Math.round(Number(config.masteryTarget) || 100) === pct;
                  return (
                    <button
                      key={pct}
                      type="button"
                      onClick={() => updateField({ masteryTarget: pct })}
                      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 font-mono text-xs font-medium transition-colors ease-m3 tnum ${
                        active
                          ? 'bg-secondary-container text-on-secondary-container'
                          : 'border border-outline/50 bg-transparent text-on-surface-variant hover:bg-on-surface/[0.06]'
                      }`}
                    >
                      {active && <Check className="h-3 w-3" strokeWidth={2.8} />}
                      {pct}%
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        )}

        <details className="m3-disclosure">
          <summary>
            <span>高级答题与接口兼容开关</span>
            <span className="ml-auto text-[11px] font-normal text-on-surface-variant">
              API 接管 / 弹题 / 课件 / 免考
            </span>
          </summary>
          <div className="space-y-0.5 px-4 pb-3 pt-1">
            <Switch
              id="enableHomeworkApi"
              checked={config.enableHomeworkApi !== false}
              onChange={(enableHomeworkApi) => updateField({ enableHomeworkApi })}
              label="知到作业优先走加密 API"
              description="关闭后仅用视觉模型作答；图片题仍自动回退视觉模型"
            />
            <Switch
              id="enableFormalExamApi"
              checked={config.enableFormalExamApi !== false}
              onChange={(enableFormalExamApi) => updateField({ enableFormalExamApi })}
              label="接管知到正式考试接口"
              description="是否交卷受上方「测验 / 作业自动提交」控制"
            />
            <Switch
              id="forceRedoAnswered"
              checked={config.forceRedoAnswered === true}
              onChange={(forceRedoAnswered) => updateField({ forceRedoAnswered })}
              label="已作答保存的题目仍重新作答"
              description="即使题目此前已暂存答案，也会重新识别并覆盖作答"
            />
            <Switch
              id="enablePopupIntercept"
              checked={config.enablePopupIntercept !== false}
              onChange={(enablePopupIntercept) => updateField({ enablePopupIntercept })}
              label="课中弹题接口拦截"
              description="只读监听官方 AI 弹题响应，未命中时回退智能答题引擎"
            />
            <Switch
              id="enableZhidaoQuiz"
              checked={config.enableZhidaoQuiz !== false}
              onChange={(enableZhidaoQuiz) => updateField({ enableZhidaoQuiz })}
              label="课中弹题优先用智慧树 AI"
              description="先尝试智慧树 AI，失败回退所配置的智能答题引擎"
            />
            <Switch
              id="enablePptReference"
              checked={config.enablePptReference !== false}
              onChange={(enablePptReference) => updateField({ enablePptReference })}
              label="PPT 课件辅助答题"
              description="自动提取 AI 智慧课知识点的 PPT 文本注入答题参考"
            />
            <Switch
              id="skipAiFreeExam"
              checked={config.skipAiFreeExam !== false}
              onChange={(skipAiFreeExam) => updateField({ skipAiFreeExam })}
              label="AI 智慧课跳过免考知识点考核"
              description="跳过免考节点的考核，不影响必学视频与文档补齐"
            />
            <Switch
              id="enableExamApi"
              checked={config.enableExamApi !== false}
              onChange={(enableExamApi) => updateField({ enableExamApi })}
              label="接口版自动完成计分考试"
              description="视频刷完后通过接口作答并交卷（仅对 AI 智慧课生效）"
            />
            <Switch
              id="enableReviewExamApi"
              checked={config.enableReviewExamApi === true}
              onChange={(enableReviewExamApi) => updateField({ enableReviewExamApi })}
              label="复习 / 模拟考试接口作答"
              description="捕获新打开的复习/模拟考页直接作答交卷（正式考试请勿开启）"
            />
          </div>
        </details>
      </div>
    </section>
  );
}
