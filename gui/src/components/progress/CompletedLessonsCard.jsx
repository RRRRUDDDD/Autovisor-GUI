import { memo } from 'react';
import { BookCheck, CheckCircle2 } from 'lucide-react';

const CompletedLessonsCard = memo(function CompletedLessonsCard({ completedLessons }) {
  if (!completedLessons?.length) return null;

  return (
    <section className="rounded-[24px] bg-surface-container-low p-5">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="flex items-center gap-2 text-base font-semibold text-on-surface">
          <BookCheck className="h-4.5 w-4.5 text-success" aria-hidden="true" />
          本轮已完成课时
        </h2>
        <span className="rounded-full bg-success-container px-2.5 py-0.5 text-xs font-medium text-on-success-container tnum">
          共 {completedLessons.length} 节
        </span>
      </div>
      <ul className="max-h-56 space-y-1.5 overflow-y-auto">
        {completedLessons.map((item, idx) => (
          <li
            key={`${item.title}-${idx}`}
            className="flex items-center justify-between gap-3 rounded-2xl bg-surface-container px-3.5 py-2.5 text-xs"
          >
            <span className="flex min-w-0 items-center gap-2">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-success" />
              <span className="truncate font-medium text-on-surface">{item.title}</span>
            </span>
            <span className="shrink-0 font-mono text-on-surface-variant tnum">{item.time}</span>
          </li>
        ))}
      </ul>
    </section>
  );
});

export default CompletedLessonsCard;
