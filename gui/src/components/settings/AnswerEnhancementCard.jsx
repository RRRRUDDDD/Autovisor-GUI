import { Check, Sparkles } from 'lucide-react';
import Label from '../ui/Label';
import InfoHint from '../ui/InfoHint';
import NumberInput from '../ui/NumberInput';
import Switch from '../ui/Switch';

const MASTERY_PRESETS = [80, 90, 100];

export default function AnswerEnhancementCard({
  config,
  updateField,
  onNumberValidity,
}) {
  const showMasteryTarget = config.enableMastery !== false || config.enableExamApi !== false;

  return (
    <section className="flex flex-col rounded-[24px] bg-surface-container-low p-6 lg:col-span-2">
      <div className="mb-5 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-tertiary-container text-on-tertiary-container">
            <Sparkles className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <h2 className="text-base font-semibold text-on-surface">课程作答策略</h2>
            <p className="text-xs text-on-surface-variant">
              知到作业/考试接口接管、错题重做、课中弹题、PPT 课件辅助与 AI 智慧课掌握度目标（写入 config.ini）
            </p>
          </div>
        </div>
      </div>

      <div className="space-y-5">
        <div className="space-y-3">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-on-surface-variant">
            知到作业 / 考试与作答策略
          </h3>
          <div className="space-y-1">
            <Switch
              id="enableHomeworkApi"
              checked={config.enableHomeworkApi !== false}
              onChange={(enableHomeworkApi) => updateField({ enableHomeworkApi })}
              label="知到作业优先走加密 API"
              description="关闭后仅使用视觉模型作答；开启时图片题仍会自动回退视觉模型"
            />
            <Switch
              id="enableFormalExamApi"
              checked={config.enableFormalExamApi !== false}
              onChange={(enableFormalExamApi) => updateField({ enableFormalExamApi })}
              label="接管知到正式考试接口"
              description="交卷受上方「智能答题引擎」中的「测验 / 作业自动提交」控制"
            />
            <Switch
              id="forceRedoAnswered"
              checked={config.forceRedoAnswered === true}
              onChange={(forceRedoAnswered) => updateField({ forceRedoAnswered })}
              label="已作答保存的题目仍重新作答"
              description="开启后，答题时即使题目此前已作答并保存（暂存），也会重新识别并覆盖作答"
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
        </div>

        <div className="space-y-3 border-t border-outline-variant/60 pt-4">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-on-surface-variant">
            课中弹题与 AI 智慧课
          </h3>
          <div className="space-y-1">
            <Switch
              id="enablePopupIntercept"
              checked={config.enablePopupIntercept !== false}
              onChange={(enablePopupIntercept) => updateField({ enablePopupIntercept })}
              label="课中弹题接口拦截"
              description="只读监听官方 AI 弹题响应，未命中时静默回退智能答题引擎"
            />
            <Switch
              id="enableZhidaoQuiz"
              checked={config.enableZhidaoQuiz !== false}
              onChange={(enableZhidaoQuiz) => updateField({ enableZhidaoQuiz })}
              label="课中弹题优先用智慧树 AI"
              description="自动答题时先试智慧树 AI，失败回退所配置的智能答题引擎"
            />
            <Switch
              id="enablePptReference"
              checked={config.enablePptReference !== false}
              onChange={(enablePptReference) => updateField({ enablePptReference })}
              label="PPT 课件辅助答题"
              description="自动提取 AI 智慧课知识点的 PPT 文本并注入答题参考"
            />
            <Switch
              id="enableMastery"
              checked={config.enableMastery !== false}
              onChange={(enableMastery) => updateField({ enableMastery })}
              label="AI 智慧课自动刷掌握度"
              description="视频刷完后自动刷知识点掌握度题目（仅对 AI 智慧课生效）"
            />
            <Switch
              id="skipAiFreeExam"
              checked={config.skipAiFreeExam !== false}
              onChange={(skipAiFreeExam) => updateField({ skipAiFreeExam })}
              label="AI 智慧课跳过免考知识点考核"
              description="仅在掌握度与接口考核阶段跳过免考节点，不影响必学视频与文档资源补齐"
            />
            <Switch
              id="enableExamApi"
              checked={config.enableExamApi !== false}
              onChange={(enableExamApi) => updateField({ enableExamApi })}
              label="接口版自动完成计分考试"
              description="视频刷完后通过接口作答并交卷，成绩达标即跳过该知识点（仅对 AI 智慧课生效）"
            />
            {showMasteryTarget && (
              <div className="my-2 space-y-2 rounded-2xl bg-surface-container px-4 py-3.5 animate-fade-in">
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
                <p className="text-[11px] leading-relaxed text-on-surface-variant">
                  同时用于接口版计分考试与知识点掌握度刷题
                </p>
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
            <Switch
              id="enableReviewExamApi"
              checked={config.enableReviewExamApi === true}
              onChange={(enableReviewExamApi) => updateField({ enableReviewExamApi })}
              label="复习 / 模拟考试接口作答"
              description="捕获新打开的复习、模拟考试页并直接作答交卷（默认关闭，正式考试请勿开启）"
            />
          </div>
        </div>
      </div>
    </section>
  );
}
