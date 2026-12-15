import { CircleHelp } from 'lucide-react';

/**
 * 小圈问号提示: 用原生 title 做悬浮说明.
 *
 * 之所以不用自绘气泡: 课程列表是可滚动容器, 绝对定位的气泡会被 overflow 裁掉,
 * 原生 title 没有这个问题, 且键盘/读屏也能读到 aria-label。
 */
export default function InfoHint({ text, label = '查看说明', className = '' }) {
  if (!text) return null;
  return (
    <button
      type="button"
      title={text}
      aria-label={label}
      className={`inline-flex shrink-0 items-center justify-center rounded-full p-0.5 text-on-surface-variant/70 transition-colors hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${className}`}
    >
      <CircleHelp className="h-3.5 w-3.5" aria-hidden="true" />
    </button>
  );
}