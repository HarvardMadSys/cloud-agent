'use client';

import { useId, type KeyboardEvent } from 'react';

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
 * stays two or three rows rather than a menu. A segment's note shows on hover
 * and describes it to assistive technology.
 */
export function SegmentedChoice({
  name,
  label,
  value,
  options,
  optionLabels = {},
  optionNotes = {},
  manual = false,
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
  onChange: (next: string) => void;
}) {
  const id = useId();
  return (
    <div
      role="radiogroup"
      aria-label={label}
      onKeyDown={manual ? moveWithoutChoosing : undefined}
      className="flex min-w-0 flex-wrap gap-0.5 rounded-lg bg-surface-muted p-0.5"
    >
      {options.map((option, index) => {
        const note = optionNotes[option];
        const noteId = `${id}-note-${index}`;
        return (
          <label key={option} title={note} className="relative flex min-w-0 flex-auto">
            <input
              type="radio"
              name={name}
              value={option}
              checked={option === value}
              onChange={() => onChange(option)}
              aria-describedby={note ? noteId : undefined}
              className="peer sr-only"
            />
            <span className="flex min-h-7 w-full cursor-pointer items-center justify-center rounded-md px-2 py-1 text-center text-xs text-muted transition-colors duration-[var(--ui-duration-fast)] ease-[var(--ui-ease)] hover:text-foreground peer-checked:bg-surface-raised peer-checked:font-medium peer-checked:text-foreground peer-checked:shadow-sm peer-focus-visible:ring-2 peer-focus-visible:ring-accent/40 [@media(pointer:coarse)]:min-h-10">
              <span className="truncate">{optionLabels[option] ?? option}</span>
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
