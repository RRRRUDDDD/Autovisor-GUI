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
 * 课程卡片状态: 不再只用「学习进度 100%」判定整门课完成。
 *
 * 三态:
 * - success: 资源已刷完 且 掌握度达标 -> 真正完成
 * - warning: 资源已刷完, 但掌握度未达标 / 未统计 -> 不能叫"已完成"
 * - neutral: 资源还没刷完 -> 显示进度
 */
export function resolveCourseBadge(progress, record) {
  const progressPct = parseProgressPercent(progress);
  const masteryPct =
    record && Number.isFinite(Number(record.percent)) ? Number(record.percent) : null;
  const target =
    record && Number.isFinite(Number(record.target))
      ? Number(record.target)
      : DEFAULT_MASTERY_TARGET;

  if (progressPct === null || progressPct < 100) {
    return {
      tone: 'neutral',
      label: progressPct === null ? (progress ? `进度 ${progress}` : '') : `进度 ${progressPct}%`,
    };
  }

  if (masteryPct === null) {
    return {
      tone: 'warning',
      label: '资源已完成 · 掌握度未知',
      title: '还没有跑过掌握度阶段, 不代表整门课已完成',
    };
  }
  if (masteryPct >= target) {
    return { tone: 'success', label: `已完成 · 掌握度 ${masteryPct}%` };
  }
  return {
    tone: 'warning',
    label: `资源已完成 · 掌握度 ${masteryPct}%`,
    title: `掌握度未达到 ${target}%, 这门课还不算完成`,
  };
}

/** 从 { courses: { <url>: record } } 里按课程地址取记录 */
export function masteryRecordFor(payload, courseUrl) {
  const courses = payload?.courses;
  if (!courses || !courseUrl) return null;
  return courses[courseUrl] || null;
}