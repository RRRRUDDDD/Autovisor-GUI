export const DEFAULT_MASTERY_TARGET = 100;

/** 把 "100%" / "已完成" / "35%" 解析成数字百分比, 解析不出返回 null */
export function parseProgressPercent(progress) {
  if (progress === null || progress === undefined) return null;
  const text = String(progress).trim();
  if (!text) return null;
  if (text === '已完成') return 100;
  const matched = text.match(/(\d+(?:\.\d+)?)\s*%/);
  if (!matched) return null;
  const value = Number(matched[1]);
  return Number.isFinite(value) ? value : null;
}

/**
 * 课程卡片状态拆成两个独立徽章:
 * - 资源徽章: 只看学习进度(视频/文档), 100% 显示绿色「资源已完成」
 * - 掌握度徽章: 掌握度未知=橙色, 未达标=橙色, 达标=绿色
 *
 * 拆开的原因: 之前把两者合成一个「已完成」, 学习进度 100% 但掌握度 1% 时
 * 会让人误以为整门课已经学完。
 */
export function resolveCourseBadges(progress, record) {
  const progressPct = parseProgressPercent(progress);
  const masteryPct =
    record && Number.isFinite(Number(record.percent)) ? Number(record.percent) : null;
  const target =
    record && Number.isFinite(Number(record.target))
      ? Number(record.target)
      : DEFAULT_MASTERY_TARGET;

  const resource =
    progressPct !== null && progressPct >= 100
      ? { tone: 'success', label: '资源已完成' }
      : {
          tone: 'neutral',
          label:
            progressPct === null
              ? progress
                ? `进度 ${progress}`
                : ''
              : `进度 ${progressPct}%`,
        };

  let mastery;
  if (masteryPct === null) {
    mastery = {
      tone: 'neutral',
      label: '掌握度未知',
      title: '还没有跑过掌握度阶段, 不代表整门课已完成',
    };
  } else if (masteryPct >= target) {
    mastery = { tone: 'success', label: `掌握度 ${masteryPct}%` };
  } else {
    mastery = {
      tone: 'neutral',
      label: `掌握度 ${masteryPct}%`,
      title: `掌握度未达到 ${target}%, 这门课还不算完成`,
    };
  }

  return {
    resource,
    mastery,
    completed: resource.tone === 'success' && mastery.tone === 'success',
  };
}

/** 从 { courses: { <url>: record } } 里按课程地址取记录 */
export function masteryRecordFor(payload, courseUrl) {
  const courses = payload?.courses;
  if (!courses || !courseUrl) return null;
  return courses[courseUrl] || null;
}