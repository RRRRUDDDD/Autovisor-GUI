import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { CircleHelp } from 'lucide-react';

const BUBBLE_WIDTH = 264;

/**
 * 小圈问号提示。
 *
 * 不用原生 title: Chromium 的 title 气泡在同一个元素上第二次悬停经常不弹,
 * 而且会等 1 秒、样式不可控。这里用 portal + fixed 定位自绘气泡,
 * 既不受列表滚动容器 overflow 裁剪, 也能稳定地反复显示。
 */
export default function InfoHint({ text, label = '查看说明', className = '' }) {
  const anchorRef = useRef(null);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState({ top: 0, left: 0, above: true });
  const tooltipId = useId();

  useLayoutEffect(() => {
    if (!open || !anchorRef.current) return;
    const rect = anchorRef.current.getBoundingClientRect();
    const left = Math.max(
      8,
      Math.min(
        rect.left + rect.width / 2 - BUBBLE_WIDTH / 2,
        window.innerWidth - BUBBLE_WIDTH - 8
      )
    );
    const above = rect.top > 150;
    setPos({ top: above ? rect.top - 8 : rect.bottom + 8, left, above });
  }, [open]);

  // 滚动/改窗口大小时直接收起, 避免气泡停在错误位置
  useEffect(() => {
    if (!open) return undefined;
    const close = () => setOpen(false);
    window.addEventListener('scroll', close, true);
    window.addEventListener('resize', close);
    return () => {
      window.removeEventListener('scroll', close, true);
      window.removeEventListener('resize', close);
    };
  }, [open]);

  if (!text) return null;

  return (
    <>
      <button
        ref={anchorRef}
        type="button"
        aria-label={label}
        aria-describedby={open ? tooltipId : undefined}
        onMouseEnter={() => setOpen(true)}
        onMouseLeave={() => setOpen(false)}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        className={`inline-flex shrink-0 items-center justify-center rounded-full p-0.5 text-on-surface-variant/70 transition-colors hover:text-on-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary ${className}`}
      >
        <CircleHelp className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      {open &&
        createPortal(
          <span
            id={tooltipId}
            role="tooltip"
            style={{
              position: 'fixed',
              top: pos.top,
              left: pos.left,
              width: BUBBLE_WIDTH,
              transform: pos.above ? 'translateY(-100%)' : 'none',
            }}
            className="pointer-events-none z-[9999] rounded-xl border border-outline-variant bg-surface-container-highest px-3 py-2 text-[11px] leading-relaxed text-on-surface shadow-lg"
          >
            {text}
          </span>,
          document.body
        )}
    </>
  );
}