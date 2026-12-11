// Money as the control plane keeps it, and as people read it.
//
// An amount is a whole number of millionths of a US dollar ("micro-dollars",
// in fields named `…_microusd`): `5000000` is $5.00. A price is the same unit
// per million tokens: `2800000` is $2.80 per million tokens. Both convert the
// same way, and never through a float: `1.005 * 1_000_000` is not `1005000`.

/** Micro-dollars in one US dollar. */
const MICROUSD_PER_USD = 1_000_000;
/** How many decimal places of a dollar a micro-dollar keeps. */
const DECIMALS = 6;
const MICROUSD_PER_CENT = 10_000;

/** How many whole `unit`s are in `amount`, and what is left over; exact for whole numbers. */
function divide(amount: number, unit: number): [whole: number, rest: number] {
  const rest = amount % unit;
  return [(amount - rest) / unit, rest];
}

/** An amount as a whole number of micro-dollars and its sign; `null` when it is not a number. */
function magnitude(microusd: number): { negative: boolean; amount: number } | null {
  if (!Number.isFinite(microusd)) return null;
  const whole = Math.round(microusd);
  return { negative: whole < 0, amount: Math.abs(whole) };
}

/** Every decimal the amount has, and at least two: `2.80`, `0.0042`, `1,000.00`. */
function exactDigits(amount: number): string {
  const [dollars, rest] = divide(amount, MICROUSD_PER_USD);
  const decimals = String(rest)
    .padStart(DECIMALS, '0')
    .replace(/0{1,4}$/, '');
  return `${dollars.toLocaleString('en-US')}.${decimals}`;
}

/** Two decimals, to the nearest cent: `3.20`. */
function centDigits(amount: number): string {
  const [cents] = divide(amount + MICROUSD_PER_CENT / 2, MICROUSD_PER_CENT);
  const [dollars, rest] = divide(cents, 100);
  return `${dollars.toLocaleString('en-US')}.${String(rest).padStart(2, '0')}`;
}

/**
 * Micro-dollars for reading: `$3.20`.
 *
 * Two decimals, to the nearest cent. `precise` keeps every decimal the amount
 * has, and at least two, where the exact amount matters: a price (`$0.15`,
 * `$2.80`) and an administrator's tables (`$0.0042`).
 *
 * The symbol and the grouping are fixed, not the reader's locale's: an amount
 * here is always US dollars and reads the same to everyone.
 */
export function formatUsd(
  microusd: number,
  { precise = false }: { precise?: boolean } = {},
): string {
  const value = magnitude(microusd);
  if (value === null) return '—';
  const digits = precise ? exactDigits(value.amount) : centDigits(value.amount);
  // An amount that rounds to nothing has no sign.
  return `${value.negative && /[1-9]/.test(digits) ? '-' : ''}$${digits}`;
}

/** Micro-dollars in a ten-thousandth of a dollar: the last place a cost in a column shows. */
const MICROUSD_PER_COST_PLACE = 100;
/** Ten-thousandths in a dollar. */
const COST_PLACES_PER_USD = 10_000;

/** Four decimals, to the nearest ten-thousandth of a dollar: `1,234.5000`. */
function costDigits(amount: number): string {
  const [places] = divide(amount + MICROUSD_PER_COST_PLACE / 2, MICROUSD_PER_COST_PLACE);
  const [dollars, rest] = divide(places, COST_PLACES_PER_USD);
  return `${dollars.toLocaleString('en-US')}.${String(rest).padStart(4, '0')}`;
}

/**
 * A cost in a column of costs: `$3.3010`.
 *
 * Always four decimals, to the nearest ten-thousandth of a dollar, so the
 * digits of a column line up whatever each amount is. A cost that rounds to
 * nothing but is not nothing reads `<$0.0001`, never `$0.0000`.
 */
export function formatUsdCost(microusd: number): string {
  const value = magnitude(microusd);
  if (value === null) return '—';
  if (!value.negative && value.amount > 0 && value.amount < MICROUSD_PER_COST_PLACE / 2) {
    return '<$0.0001';
  }
  const digits = costDigits(value.amount);
  return `${value.negative && /[1-9]/.test(digits) ? '-' : ''}$${digits}`;
}
