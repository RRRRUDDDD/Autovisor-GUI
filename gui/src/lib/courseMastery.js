export const DEFAULT_MASTERY_TARGET = 100;

/** 严格解析有限数字，拒绝 null / undefined / 空串 / boolean，避免隐式强转成 0 或 1 */
function parseFiniteNumber(value) {
  if (value === null || value === undefined || typeof value === 'boolean') return null;
  if (typeof value === 'string' && value.trim() === '') return null;
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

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
 * - 资源徽章: 只看学习进度(视频/文档); AI 智慧课 100% 显示绿色「资源已完成」, 非 AI 智慧课保持「已完成」
 * - 掌握度徽章: 掌握度未知=中性灰, 未全部达标=中性灰, 全部知识点达标=绿色
 *
 * 注意: 后端写入的 percent 是「达标知识点个数占比」(done / total * 100),
 * 而 target 是「单个知识点的目标分值」(如 80%), 两者量纲不同, 不能用 percent >= target 判完成。
 */
export function resolveCourseBadges(progress, record, { isMasteryCourse = true } = {}) {
  const progressPct = parseProgressPercent(progress);
  const done = parseFiniteNumber(record?.done);
  const total = parseFiniteNumber(record?.total);
  const rawPercent = parseFiniteNumber(record?.percent);
  const masteryPct =
    rawPercent !== null
      ? rawPercent
      : total !== null && total > 0 && done !== null
        ? Math.round((Math.max(0, done) / total) * 1000) / 10
        : null;
  const target = parseFiniteNumber(record?.target) ?? DEFAULT_MASTERY_TARGET;

  const resource =
    progressPct !== null && progressPct >= 100
      ? { tone: 'success', label: isMasteryCourse ? '资源已完成' : '已完成' }
      : {
          tone: 'neutral',
          label:
            progressPct === null
              ? progress
                ? `进度 ${progress}`
                : ''
              : `进度 ${progressPct}%`,
        };

  const hasNodeCounts = total !== null && total > 0;
  const masteryComplete = hasNodeCounts
    ? done !== null && done >= total
    : total === null && masteryPct !== null && masteryPct >= 100;

  let mastery;
  if (masteryPct === null) {
    mastery = {
      tone: 'neutral',
      label: '掌握度未知',
      title: '还没有跑过掌握度阶段，不代表整门课已完成',
    };
  } else if (masteryComplete) {
    mastery = {
      tone: 'success',
      label: `掌握度 ${masteryPct}%`,
      title: hasNodeCounts
        ? `全部 ${total} 个知识点均已达到单点目标 ${target}%`
        : `全部知识点均已达到单点目标 ${target}%`,
    };
  } else {
    mastery = {
      tone: 'neutral',
      label: `掌握度 ${masteryPct}%`,
      title:
        hasNodeCounts && done !== null
          ? `仅 ${done}/${total} 个知识点达到单点目标 ${target}%（达标率 ${masteryPct}%），这门课还不算完成`
          : `知识点达标率为 ${masteryPct}%（未全部达到单点目标 ${target}%），这门课还不算完成`,
    };
  }

  return {
    resource,
    mastery,
    completed: isMasteryCourse
      ? resource.tone === 'success' && mastery.tone === 'success'
      : resource.tone === 'success',
  };
}

/** 从 { courses: { <url>: record } } 里按课程地址取记录 */
export function masteryRecordFor(payload, courseUrl) {
  const courses = payload?.courses;
  if (!courses || typeof courseUrl !== 'string') return null;
  const key = courseUrl.trim();
  if (!key) return null;
  return courses[key] || null;
}