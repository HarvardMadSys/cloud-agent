'use client';

import { choiceAttributes, type ChoiceItem } from './choiceItems';
import { PILL_BAR, TravellingPill, useTravellingPill } from './travellingPill';

export interface Section extends ChoiceItem {
  /** How many changes in it are not saved, which a screen reader skips. */
  unsaved?: number;
}

/**
 * The sections of a page beside what they show: one above the other from `lg`, and in rows that
 * wrap below it. The current one's ground slides to the section chosen, in either direction. Its
 * place in the page names it, such as a `nav`.
 */
export function SectionList({
  items,
  current,
  onChange,
}: {
  items: readonly Section[];
  current: string | undefined;
  onChange: (value: string) => void;
}) {
  const { bar, pill } = useTravellingPill(current);
  return (
    <div ref={bar} className={`${PILL_BAR} flex flex-wrap gap-1 rounded-md lg:flex-col lg:gap-px`}>
      <TravellingPill pill={pill} look="quiet" />
      {items.map((item) => (
        <button
          key={item.value}
          data-segment={item.value}
          {...choiceAttributes('pressed', item.value, item.value === current)}
          onClick={() => onChange(item.value)}
          // Medium only in a column: in a row it would move the sections after it.
          className={`ui-segment relative flex min-h-11 shrink-0 items-center justify-between gap-3 rounded-md px-2.5 py-2 text-left text-sm transition-[color] focus-visible:-outline-offset-2 group-data-[travelling]/pills:!bg-transparent lg:min-h-9 lg:py-1.5 [@media(pointer:coarse)]:min-h-11 ${
            item.value === current
              ? 'bg-surface-hover text-foreground lg:font-medium'
              : 'text-secondary hover:bg-surface-hover hover:text-foreground'
          }`}
        >
          <span>{item.label}</span>
          {item.unsaved ? (
            <span
              aria-hidden="true"
              className="min-w-[18px] rounded-full bg-status-info-tint px-[5px] text-center text-xs font-semibold leading-4 text-status-info"
            >
              {item.unsaved}
            </span>
          ) : null}
        </button>
      ))}
    </div>
  );
}
