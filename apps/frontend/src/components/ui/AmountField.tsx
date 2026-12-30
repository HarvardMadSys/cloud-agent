'use client';

import { useState, type KeyboardEvent, type ReactNode } from 'react';

import {
  amountIn,
  amountSizes,
  fittingSize,
  storedAmount,
  typedNumber,
  type AmountSize,
} from '@/lib/amounts';
import { Select } from './Select';

/** A longer number than this widens its field, which otherwise keeps one width in a column. */
const USUAL_DIGITS = 9;

interface Shown {
  /** What `text` and `size` say, in the stored unit. */
  value: number | null;
  text: string;
  size: AmountSize | undefined;
}

/** The menu's value for the choice that is no amount. */
const OTHER = 'other';

const written = (value: number | null, size: AmountSize | undefined) =>
  value === null || Number.isNaN(value) ? '' : String(amountIn(value, size));

/** `last` is the size where the value is no number to choose one by. */
function shownFor(value: number | null, sizes: AmountSize[], last?: AmountSize): Shown {
  const known = value !== null && !Number.isNaN(value);
  const size = known ? fittingSize(value, sizes) : (last ?? sizes[0]);
  return { value, text: written(value, size), size };
}

/**
 * A number with its unit: `4` `hours`. It is stored in `unit` and typed in the size the menu shows,
 * which opens at the largest that gives a whole number. A unit without other sizes stands as text,
 * and a plain count has none.
 *
 * The typed text stays as it is until the field loses the focus. The field refuses nothing: its
 * form says what is allowed.
 */
export function AmountField({
  value,
  onChange,
  unit,
  minimum = Number.NEGATIVE_INFINITY,
  maximum = Number.POSITIVE_INFINITY,
  label,
  emptyIn,
  other,
  ...input
}: {
  /** In the stored unit. Null for an empty field, NaN for a text that is no number. */
  value: number | null;
  onChange: (value: number | null) => void;
  /** The stored unit: `seconds`, `MiB`, `per hour`. */
  unit?: string;
  /** In the stored unit; the arrow keys stop there. */
  minimum?: number;
  maximum?: number;
  /** What the amount is, for the name of the menu of units. */
  label: string;
  /** The size that the menu shows for a field that opens empty, such as `days`. */
  emptyIn?: string;
  /** A last choice in the menu that is no amount, such as a date, with the field it is typed in. */
  other?: { name: string; chosen: boolean; onChoose: (chosen: boolean) => void; field: ReactNode };
  id?: string;
  'aria-label'?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean;
}) {
  const sizes = amountSizes(unit);
  const [shown, setShown] = useState(() => {
    const opening = sizes.find(({ name }) => name === emptyIn);
    return shownFor(value, sizes, opening);
  });
  // Another value than the one typed: a refresh, or an edit taken back.
  if (!Object.is(shown.value, value)) setShown(shownFor(value, sizes, shown.size));

  const show = (text: string, size: AmountSize | undefined) => {
    const typed = typedNumber(text);
    const next = typed === null ? null : storedAmount(typed, size);
    setShown({ value: next, text, size });
    if (!Object.is(next, value)) onChange(next);
  };

  const step = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    const by = (event.shiftKey ? 10 : 1) * (event.key === 'ArrowUp' ? 1 : -1);
    const from = typedNumber(shown.text) || 0;
    const next = Math.min(
      Math.max(storedAmount(from + by, shown.size), minimum),
      Math.max(minimum, maximum),
    );
    show(written(next, shown.size), shown.size);
  };

  const digits = shown.text.length;
  return (
    <div
      className={`flex min-w-0 max-w-full items-center gap-2 ${other?.chosen ? 'max-[899px]:flex-wrap' : 'justify-end'}`}
    >
      {other?.chosen ? (
        other.field
      ) : (
        <input
          {...input}
          type="text"
          inputMode="decimal"
          autoComplete="off"
          spellCheck={false}
          value={shown.text}
          onChange={(event) => show(event.target.value, shown.size)}
          onKeyDown={step}
          onBlur={() => {
            if (shown.value !== null && !Number.isNaN(shown.value))
              setShown({ ...shown, text: written(shown.value, shown.size) });
          }}
          style={digits > USUAL_DIGITS ? { width: `calc(${digits}ch + 1.5rem)` } : undefined}
          className={`ui-input min-w-0 text-right tabular-nums ${sizes.length ? 'w-[104px] max-[899px]:w-[76px]' : 'w-[104px]'}`}
        />
      )}
      {sizes.length > 1 ? (
        <div className={`shrink-0 ${other ? 'w-[128px]' : 'w-[108px] max-[899px]:w-[104px]'}`}>
          <Select
            aria-label={`Unit of ${label}`}
            value={other?.chosen ? OTHER : (shown.size?.name ?? '')}
            options={[
              ...sizes.map(({ name }) => ({ value: name, label: name })),
              ...(other ? [{ value: OTHER, label: other.name }] : []),
            ]}
            onValueChange={(name) => {
              if ((name === OTHER) !== Boolean(other?.chosen)) other?.onChoose(name === OTHER);
              if (name !== OTHER)
                show(
                  shown.text,
                  sizes.find((size) => size.name === name),
                );
            }}
            className="ui-input w-full"
          />
        </div>
      ) : sizes.length === 1 ? (
        <span className="w-[108px] shrink-0 pl-[11px] text-left text-sm text-secondary max-[899px]:w-[104px]">
          {sizes[0].name}
        </span>
      ) : null}
    </div>
  );
}
