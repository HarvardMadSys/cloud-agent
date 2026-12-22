'use client';

import { useId, type KeyboardEvent } from 'react';
import { PILL_BAR, TravellingPill, useTravellingPill } from '@/components/ui/travellingPill';
import { Checkmark } from './PickerOptions';

const STEPS: Record<string, number> = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };

/**
 * Manual activation: the arrow keys, Home and End move focus without choosing, and Space (natively)
 * or Enter chooses the focused segment.
 */
function moveWithoutChoosing(event: KeyboardEvent<HTMLDivElement>) {
  const radios = [...event.currentTarget.querySelectorAll<HTMLInputElement>('input[type="radio"]')];
  const at = radios.indexOf(event.target as HTMLInputElement);
  if (at < 0) return;
  if (event.key === 'Enter') {
    event.preventDefault();
    radios[at].click();
    return;
  }
  const step = STEPS[event.key];
  let next = -1;
  if (event.key === 'Home') next = 0;
  else if (event.key === 'End') next = radios.length - 1;
  else if (step) next = (at + step + radios.length) % radios.length;
  if (next < 0) return;
  event.preventDefault();
  radios[next].focus();
}

/**
 * One choice among a few, as native radio buttons, on segments of one bar or, as a `list`, a row
 * each (one sideways row below the `sm` width). `manual` is for a choice with effects beyond
 * itself.
 */

/** Only the ink is eased: the pill that travels to a segment hands over to its ground. */
const SEGMENT =
  'flex min-h-7 w-full cursor-pointer items-center justify-center rounded-md px-2 py-1 text-center text-xs text-secondary transition-[color] hover:text-foreground peer-checked:bg-surface-raised peer-checked:font-medium peer-checked:text-foreground peer-checked:shadow-sm group-data-[travelling]/pills:!bg-transparent group-data-[travelling]/pills:!shadow-none peer-focus-visible:ring-2 peer-focus-visible:ring-focus [@media(pointer:coarse)]:min-h-10';

const ROW =
  'flex min-h-8 w-full cursor-pointer items-center gap-2 whitespace-nowrap rounded-lg px-2.5 py-1 text-left text-[13px] leading-5 text-foreground transition-colors hover:bg-surface-hover peer-checked:bg-accent-subtle peer-checked:font-medium peer-checked:text-accent peer-focus-visible:ring-2 peer-focus-visible:ring-inset peer-focus-visible:ring-focus [@media(pointer:coarse)]:min-h-11';

export function SegmentedChoice({
  name,
  label,
  value,
  options,
  optionLabels = {},
  optionNotes = {},
  manual = false,
  layout = 'bar',
  onChange,
}: {
  /** The radio group's form name, unique on the page. */
  name: string;
  label: string;
  value: string;
  options: string[];
  optionLabels?: Record<string, string>;
  optionNotes?: Record<string, string>;
  /** Whether the arrow keys only move focus (`moveWithoutChoosing`). */
  manual?: boolean;
  layout?: 'bar' | 'list';
  onChange: (next: string) => void;
}) {
  const id = useId();
  const list = layout === 'list';
  const { bar, pill } = useTravellingPill(value);
  return (
    <div
      ref={bar}
      role="radiogroup"
      aria-label={label}
      onKeyDown={manual ? moveWithoutChoosing : undefined}
      className={
        list
          ? 'flex w-max min-w-full gap-0.5 sm:w-auto sm:flex-col sm:gap-px'
          : `${PILL_BAR} flex min-w-0 flex-wrap gap-0.5 rounded-lg bg-surface-muted p-0.5`
      }
    >
      {list ? null : <TravellingPill pill={pill} />}
      {options.map((option, index) => {
        const note = optionNotes[option];
        const noteId = `${id}-note-${index}`;
        return (
          <label
            key={option}
            title={note}
            className={`relative flex min-w-0 ${list ? 'shrink-0' : 'flex-auto'}`}
          >
            <input
              type="radio"
              name={name}
              value={option}
              checked={option === value}
              onChange={() => onChange(option)}
              aria-describedby={note ? noteId : undefined}
              className="peer sr-only"
            />
            <span className={list ? ROW : SEGMENT}>
              <span className={`truncate ${list ? 'min-w-0 flex-1' : ''}`}>
                {optionLabels[option] ?? option}
              </span>
              {list && option === value ? <Checkmark /> : null}
            </span>
            {note ? (
              <span id={noteId} hidden>
                {note}
              </span>
            ) : null}
          </label>
        );
      })}
    </div>
  );
}
