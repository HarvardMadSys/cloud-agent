'use client';

// The header of a to-do's section in the step list: the to-do, how many steps
// ran for it, how many failed and how long it took. It opens and folds the rows.

import { useT } from '@/components/providers';
import { formatDuration } from '@/lib/metricFormat';
import type { Translator } from '@/lib/i18n/translate';
import { failedCount, sectionDuration, type TodoSection } from './planSections';

const NUMBERED = /^[1-9]\d*$/;

/** "#2 Write analyze.py": the number and the words, each where it was recorded. */
export function todoName(t: Translator, { id, subject }: { id?: string; subject?: string }) {
  const numbered = id !== undefined && NUMBERED.test(id);
  if (!subject) return t('trajectory.section.unnamed', { id: numbered ? `#${id}` : (id ?? '') });
  return numbered ? `#${id} ${subject}` : subject;
}

/** The id of the element that holds a section's rows. */
export function sectionRowsId(section: TodoSection): string {
  return `trajectory-${encodeURIComponent(section.key)}`;
}

export function SectionHeader({
  section,
  open,
  matching,
  ongoing,
  tone,
  range,
  onToggle,
}: {
  section: TodoSection;
  open: boolean;
  /** With a search or filter on, how many of the section's steps match; else null. */
  matching: number | null;
  /** A live run is on it, so it has taken no final time yet. */
  ongoing: boolean;
  /** Classes that fade a section whose every row is faded; else empty. */
  tone: string;
  /** With an interval selected on the overview, whether any of its steps is in it. */
  range?: 'inside' | 'outside';
  onToggle: () => void;
}) {
  const t = useT();
  const failed = failedCount(section);
  const total = section.steps.length;
  const duration = ongoing ? null : formatDuration(sectionDuration(section));
  const name = todoName(t, section);
  return (
    <button
      type="button"
      data-section-key={section.key}
      data-timeline-focus={range}
      aria-expanded={open}
      aria-controls={open ? sectionRowsId(section) : undefined}
      onClick={onToggle}
      className={`ui-focus-ring flex w-full scroll-mb-52 scroll-mt-[calc(var(--trajectory-header)+0.5rem)] items-center gap-2 py-1.5 pl-2 pr-3 text-left text-[12px] transition-colors hover:bg-surface-hover ${
        failed > 0 ? 'shadow-[inset_3px_0_0_0_theme(colors.rose.500)]' : ''
      } ${range === 'outside' ? 'opacity-25' : tone}`}
    >
      <svg
        aria-hidden="true"
        viewBox="0 0 20 20"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.6}
        className={`h-3.5 w-3.5 shrink-0 text-muted transition-transform duration-snappy ease-spring-snappy motion-reduce:transition-none ${open ? 'rotate-90' : ''}`}
      >
        <path strokeLinecap="round" strokeLinejoin="round" d="m8 6 4 4-4 4" />
      </svg>
      <span title={name} className="min-w-0 flex-1 truncate font-medium text-foreground">
        {name}
      </span>
      {failed > 0 ? (
        <span className="shrink-0 tabular-nums text-red-600 dark:text-red-400">
          {t('trajectory.section.failed', { count: failed })}
        </span>
      ) : null}
      <span className="shrink-0 tabular-nums text-muted">
        {matching === null
          ? t(total === 1 ? 'trajectory.steps.one' : 'trajectory.steps.other', { count: total })
          : t('trajectory.section.matching', { count: matching, total })}
      </span>
      {duration ? <span className="shrink-0 tabular-nums text-muted">{duration}</span> : null}
    </button>
  );
}
