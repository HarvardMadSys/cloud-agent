'use client';

import { useState, type KeyboardEvent, type ReactNode } from 'react';

import {
  amountIn,
  amountSizes,
  fittingSize,
  storedAmount,
  typedNumber,
  wholeAmount,
  wholeAmountIn,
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

/** From a typed number to what is stored, and back. */
const conversion = (whole = false) =>
  whole
    ? { stored: wholeAmount, inSize: wholeAmountIn }
    : { stored: storedAmount, inSize: amountIn };

/** `last` is the size where the value is no number to choose one by. */
function sizeFor(value: number | null, sizes: AmountSize[], last?: AmountSize) {
  const known = value !== null && !Number.isNaN(value);
  return known ? fittingSize(value, sizes) : (last ?? sizes[0]);
}

/**
 * A number with its unit: `4` `hours`. It is stored in `unit` and typed in the size the menu shows,
 * which opens at the largest that gives a whole number. A unit without other sizes stands as text,
 * and a plain count has none.
 *
 * The typed text stays as it is until the field loses the focus. The field refuses nothing: its
 * form says what is allowed.
 *
 * Where a 0 is no amount, `zero` stands in its place, and what is typed replaces it. A field that
 * was emptied has no value and does not say it.
 */
export function AmountField({
  value,
  onChange,
  unit,
  whole,
  minimum = Number.NEGATIVE_INFINITY,
  maximum = Number.POSITIVE_INFINITY,
  label,
  emptyIn,
  zero,
  other,
  ...input
}: {
  /** In the stored unit. Null for an empty field, NaN for a text that is no number. */
  value: number | null;
  onChange: (value: number | null) => void;
  /** The stored unit: `seconds`, `MiB`, `per hour`. */
  unit?: string;
  /** Only whole numbers of it are stored, to which an amount in a larger unit is rounded. */
  whole?: boolean;
  /** In the stored unit; the arrow keys stop there. */
  minimum?: number;
  maximum?: number;
  /** What the amount is, for the name of the menu of units. */
  label: string;
  /** The size that the menu shows for a field that opens empty, such as `days`. */
  emptyIn?: string;
  /** What a 0 is called, such as `No limit`. */
  zero?: string;
  /** A last choice in the menu that is no amount, such as a date, with the field it is typed in. */
  other?: { name: string; chosen: boolean; onChoose: (chosen: boolean) => void; field: ReactNode };
  id?: string;
  'aria-label'?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean;
}) {
  const sizes = amountSizes(unit);
  const { stored, inSize } = conversion(whole);
  const written = (amount: number | null, size: AmountSize | undefined): Shown => {
    const none = amount === null || Number.isNaN(amount) || (amount === 0 && zero);
    return { value: amount, text: none ? '' : String(inSize(amount, size)), size };
  };
  const [shown, setShown] = useState(() => {
    const opening = sizes.find(({ name }) => name === emptyIn);
    return written(value, sizeFor(value, sizes, opening));
  });
  // Another value than the one typed: a refresh, or an edit taken back.
  if (!Object.is(shown.value, value)) setShown(written(value, sizeFor(value, sizes, shown.size)));

  const show = (next: Shown) => {
    setShown(next);
    if (!Object.is(next.value, value)) onChange(next.value);
  };
  const take = (text: string, size: AmountSize | undefined) => {
    const typed = typedNumber(text);
    show({ value: typed === null ? null : stored(typed, size), text, size });
  };

  const step = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    const by = (event.shiftKey ? 10 : 1) * (event.key === 'ArrowUp' ? 1 : -1);
    const from = typedNumber(shown.text) || 0;
    const next = Math.min(
      Math.max(stored(from + by, shown.size), minimum),
      Math.max(minimum, maximum),
    );
    show(written(next, shown.size));
  };

  const digits = shown.text.length;
  const word = shown.value === 0 && !shown.text ? zero : undefined;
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
          placeholder={word}
          onChange={(event) => take(event.target.value, shown.size)}
          onKeyDown={step}
          onBlur={() => {
            if (shown.value !== null && !Number.isNaN(shown.value))
              setShown(written(shown.value, shown.size));
          }}
          style={digits > USUAL_DIGITS ? { width: `calc(${digits}ch + 1.5rem)` } : undefined}
          className={`ui-input w-[104px] min-w-0 text-right tabular-nums placeholder:text-foreground ${sizes.length ? (zero ? 'max-[899px]:w-[92px]' : 'max-[899px]:w-[76px]') : ''}`}
        />
      )}
      {sizes.length > 1 ? (
        <div className={`shrink-0 ${other ? 'w-[128px]' : 'w-[108px] max-[899px]:w-[112px]'}`}>
          <Select
            aria-label={`Unit of ${label}`}
            value={other?.chosen ? OTHER : (shown.size?.name ?? '')}
            options={[
              ...sizes.map(({ name }) => ({ value: name, label: name })),
              ...(other ? [{ value: OTHER, label: other.name }] : []),
            ]}
            onValueChange={(name) => {
              if ((name === OTHER) !== Boolean(other?.chosen)) other?.onChoose(name === OTHER);
              if (name === OTHER) return;
              const size = sizes.find((one) => one.name === name);
              // Without a text there is no number to read in another size.
              if (shown.text) take(shown.text, size);
              else show({ ...shown, size });
            }}
            className="ui-input w-full"
          />
        </div>
      ) : sizes.length === 1 ? (
        <span className="w-[108px] shrink-0 pl-[11px] text-left text-sm text-secondary max-[899px]:w-[112px]">
          {sizes[0].name}
        </span>
      ) : null}
    </div>
  );
}
