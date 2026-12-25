// Amounts are whole millionths of a US dollar (`…_microusd`: `5000000` is $5.00), and a price is
// the same unit per million tokens. Never converted through a float: `1.005 * 1_000_000` is not
// `1005000`.

const MICROUSD_PER_USD = 1_000_000;
const DECIMALS = 6;
const MICROUSD_PER_CENT = 10_000;
const USD_DOLLARS = new Intl.NumberFormat('en-US');

function divide(amount: number, unit: number): [whole: number, rest: number] {
  const rest = amount % unit;
  return [(amount - rest) / unit, rest];
}

/** Null when it is not a number. */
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
  return `${USD_DOLLARS.format(dollars)}.${decimals}`;
}

/** To the nearest cent: `3.20`. */
function centDigits(amount: number): string {
  const [cents] = divide(amount + MICROUSD_PER_CENT / 2, MICROUSD_PER_CENT);
  const [dollars, rest] = divide(cents, 100);
  return `${USD_DOLLARS.format(dollars)}.${String(rest).padStart(2, '0')}`;
}

/**
 * `$3.20`, to the nearest cent; `precise` keeps every decimal (`$0.0042`). The symbol and grouping
 * are fixed: an amount is always US dollars and reads the same to everyone.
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

/** The last place a cost in a column shows: a ten-thousandth of a dollar. */
const MICROUSD_PER_COST_PLACE = 100;
const COST_PLACES_PER_USD = 10_000;

function costDigits(amount: number): string {
  const [places] = divide(amount + MICROUSD_PER_COST_PLACE / 2, MICROUSD_PER_COST_PLACE);
  const [dollars, rest] = divide(places, COST_PLACES_PER_USD);
  return `${USD_DOLLARS.format(dollars)}.${String(rest).padStart(4, '0')}`;
}

/**
 * `$3.3010`: always four decimals, so that a column lines up. One that rounds to nothing but is not
 * nothing reads `<$0.0001`.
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
