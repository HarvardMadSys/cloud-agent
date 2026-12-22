'use client';

import { useId, type KeyboardEvent } from 'react';
import { PILL_BAR, TravellingPill, useTravellingPill } from '@/components/ui/travellingPill';

/** The steps the arrow keys take through the segments. */
const STEPS: Record<string, number> = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };

/**
 * Manual activation: the arrow keys, Home and End move focus between the
 * segments without choosing, and Space (natively) or Enter chooses the one
 * focused, so passing a segment does not choose it.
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
 * One choice among a few, each on a segment of one bar: native radio buttons,
 * so Tab reaches the chosen one and the arrow keys move and choose. Where
 * choosing has effects beyond the choice, as an agent's does (another mode,
 * a level its model does not offer dropped), `manual` makes the arrow keys
 * move focus alone, and Space or Enter choose. Segments share each row and
 * wrap to another when there are more than fit, so a long list of agents
 * stays two or three rows rather than a menu. As a `list`, each choice is a
 * row of its own, the chosen one tinted and checked like a menu's chosen row:
 * for names too many or too long to share a bar, such as the agents. Below
 * the `sm` width the list lies on its side, one row that its container
 * scrolls, since a column there takes width its neighbour needs. A
 * choice's note shows on hover and describes it to assistive technology.
 */

/**
 * A segment of the bar. Its ground is there at once, with only the ink eased:
 * the pill that travels to it (`useTravellingPill`) hands over to it on landing.
 */
const SEGMENT =
  'flex min-h-7 w-full cursor-pointer items-center justify-center rounded-md px-2 py-1 text-center text-xs text-secondary transition-[color] hover:text-foreground peer-checked:bg-surface-raised peer-checked:font-medium peer-checked:text-foreground peer-checked:shadow-sm group-data-[travelling]/pills:!bg-transparent group-data-[travelling]/pills:!shadow-none peer-focus-visible:ring-2 peer-focus-visible:ring-focus [@media(pointer:coarse)]:min-h-10';

/** A row of the list, in a menu row's size and states. */
const ROW =
  'flex min-h-8 w-full cursor-pointer items-center gap-2 whitespace-nowrap rounded-lg px-2.5 py-1 text-left text-[13px] leading-5 text-foreground transition-colors hover:bg-surface-hover peer-checked:bg-accent-subtle peer-checked:font-medium peer-checked:text-accent peer-focus-visible:ring-2 peer-focus-visible:ring-inset peer-focus-visible:ring-focus [@media(pointer:coarse)]:min-h-11';

function Checkmark() {
  return (
    <svg
      aria-hidden
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      className="h-4 w-4 shrink-0"
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m5 10 3 3 7-7" />
    </svg>
  );
}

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
  /** The group's name, shown above it by the caller. */
  label: string;
  value: string;
  options: string[];
  optionLabels?: Record<string, string>;
  optionNotes?: Record<string, string>;
  /** Whether the arrow keys only move focus (`moveWithoutChoosing`). */
  manual?: boolean;
  /** Segments of one bar, or a row each. */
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
