// An amount is stored in one unit and typed and said in the one that suits its size: 14400 seconds
// is 4 hours. The words are English, as the admin console is.

export interface AmountSize {
  name: string;
  /** For exactly one of them. */
  one: string;
  /** How many of the stored unit it is. */
  factor: number;
}

const TIMES: AmountSize[] = [
  { name: 'seconds', one: 'second', factor: 1 },
  { name: 'minutes', one: 'minute', factor: 60 },
  { name: 'hours', one: 'hour', factor: 3600 },
  { name: 'days', one: 'day', factor: 86_400 },
];

const BYTES: AmountSize[] = [
  { name: 'bytes', one: 'byte', factor: 1 },
  { name: 'KiB', one: 'KiB', factor: 1024 },
  { name: 'MiB', one: 'MiB', factor: 1024 ** 2 },
  { name: 'GiB', one: 'GiB', factor: 1024 ** 3 },
  { name: 'TiB', one: 'TiB', factor: 1024 ** 4 },
];

/**
 * The sizes in which an amount stored in `unit` can be typed, smallest first. A unit without other
 * sizes, such as "per hour", is the only one, and a plain count and a port have none.
 */
export function amountSizes(unit: string | undefined): AmountSize[] {
  if (!unit || unit === 'count' || unit === 'port') return [];
  if (unit === 'millicores') return [{ name: 'cores', one: 'core', factor: 1000 }];
  if (unit === 'cores') return [{ name: 'cores', one: 'core', factor: 1 }];
  for (const family of [TIMES, BYTES]) {
    const stored = family.find((size) => size.name === unit);
    if (!stored) continue;
    return family
      .filter((size) => size.factor >= stored.factor)
      .map((size) => ({ ...size, factor: size.factor / stored.factor }));
  }
  return [{ name: unit, one: unit, factor: 1 }];
}

/** The largest of `sizes` that gives a whole number, else the smallest. */
export function fittingSize(value: number, sizes: AmountSize[]): AmountSize | undefined {
  const whole = value ? sizes.filter((size) => Number.isInteger(value / size.factor)) : [];
  return whole.at(-1) ?? sizes[0];
}

/** Without what a division by a size that is no power of two adds at the end. */
export function amountIn(value: number, size: AmountSize | undefined): number {
  return Number((value / (size?.factor ?? 1)).toPrecision(12));
}

export function storedAmount(count: number, size: AmountSize | undefined): number {
  return Number((count * (size?.factor ?? 1)).toPrecision(15));
}

/**
 * The same where only whole numbers are stored: 2.1 GiB is 2150 MiB. What is typed in the stored
 * unit itself is left as it is, and nothing becomes 0, which can mean that there is no limit.
 */
export function wholeAmount(count: number, size: AmountSize | undefined): number {
  const exact = storedAmount(count, size);
  return size && size.factor > 1 ? Math.round(exact) || Math.sign(exact) : exact;
}

/** The shortest number of `size` that `wholeAmount` stores as `value`: 2.1 for 2150 MiB in GiB. */
export function wholeAmountIn(value: number, size: AmountSize | undefined): number {
  for (let digits = 0; digits < 12; digits += 1) {
    const count = Number((value / (size?.factor ?? 1)).toFixed(digits));
    if (wholeAmount(count, size) === value) return count;
  }
  return amountIn(value, size);
}

/** `4 hours`, `128 MiB`, `1,024`. The digits of a port are a name and stand together. */
export function amountInWords(value: number, unit: string | undefined): string {
  const size = fittingSize(value, amountSizes(unit));
  const count = amountIn(value, size);
  const number = count.toLocaleString('en-US', {
    maximumFractionDigits: 6,
    useGrouping: unit !== 'port',
  });
  if (!size) return number;
  return `${number} ${count === 1 ? size.one : size.name}`;
}

/**
 * What was typed as a number: null for nothing, NaN for what is no number. Commas are read only
 * between thousands, so that "1,5" is never taken for 15.
 */
export function typedNumber(text: string): number | null {
  const typed = text.trim();
  if (!typed) return null;
  const plain = /^[-+]?\d{1,3}(,\d{3})+(\.\d*)?$/.test(typed) ? typed.replaceAll(',', '') : typed;
  return /^[-+]?(\d+\.?\d*|\.\d+)$/.test(plain) ? Number(plain) : Number.NaN;
}
