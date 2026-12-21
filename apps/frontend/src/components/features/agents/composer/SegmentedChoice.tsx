'use client';

import { useId } from 'react';

/**
 * One choice among a few, each on a segment of one bar: native radio buttons,
 * so Tab reaches the chosen one and the arrow keys move and choose. Segments
 * share each row and wrap to another when there are more than fit, so a long
 * list of agents stays two or three rows rather than a menu. A segment's note
 * shows on hover and describes it to assistive technology.
 */
export function SegmentedChoice({
  name,
  label,
  value,
  options,
  optionLabels = {},
  optionNotes = {},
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
  onChange: (next: string) => void;
}) {
  const id = useId();
  return (
    <div
      role="radiogroup"
      aria-label={label}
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
