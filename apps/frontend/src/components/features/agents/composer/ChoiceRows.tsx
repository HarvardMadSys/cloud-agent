'use client';

import { useId, type KeyboardEvent } from 'react';
import { CheckIcon } from '@/components/ui/icons';

const STEPS: Record<string, number> = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };

/**
 * Manual activation: the arrow keys, Home and End move focus without choosing, and Space (natively)
 * or Enter chooses the focused row.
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

const ROW =
  'flex min-h-8 w-full cursor-pointer items-center gap-2 whitespace-nowrap rounded-lg px-2.5 py-1 text-left text-[13px] leading-5 text-foreground transition-colors hover:bg-surface-hover peer-checked:bg-accent-subtle peer-checked:font-medium peer-checked:text-accent peer-focus-visible:ring-2 peer-focus-visible:ring-inset peer-focus-visible:ring-focus [@media(pointer:coarse)]:min-h-11';

/**
 * One choice among a few, as native radio buttons on a row each (one sideways row below the `sm`
 * width). For a choice with effects beyond itself: the arrow keys do not choose.
 */
export function ChoiceRows({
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
      onKeyDown={moveWithoutChoosing}
      className="flex w-max min-w-full gap-0.5 sm:w-auto sm:flex-col sm:gap-px"
    >
      {options.map((option, index) => {
        const note = optionNotes[option];
        const noteId = `${id}-note-${index}`;
        return (
          <label key={option} title={note} className="relative flex min-w-0 shrink-0">
            <input
              type="radio"
              name={name}
              value={option}
              checked={option === value}
              onChange={() => onChange(option)}
              aria-describedby={note ? noteId : undefined}
              className="peer sr-only"
            />
            <span className={ROW}>
              <span className="min-w-0 flex-1 truncate">{optionLabels[option] ?? option}</span>
              {option === value ? <CheckIcon /> : null}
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
