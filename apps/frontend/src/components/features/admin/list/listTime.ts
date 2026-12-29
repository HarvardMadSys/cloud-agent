const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

const two = (value: number) => String(value).padStart(2, '0');

/** The local calendar day, `back` days before that of `at`. */
const dayOf = (at: Date, back = 0) =>
  new Date(at.getFullYear(), at.getMonth(), at.getDate() - back).getTime();

/** `27 Dec`, and with its year when that is another one. */
export function listDay(at: Date, now = Date.now()): string {
  const year = at.getFullYear() === new Date(now).getFullYear() ? '' : ` ${at.getFullYear()}`;
  return `${at.getDate()} ${MONTHS[at.getMonth()]}${year}`;
}

/**
 * When a row's event was, in the reader's own time: `Today, 09:12`, `Yesterday, 18:20`,
 * `27 Dec, 18:20`, and with its year when that is another one.
 */
export function listTime(value: string | number | null | undefined, now = Date.now()): string {
  const at = new Date(value ?? NaN);
  if (!Number.isFinite(at.getTime())) return 'Unavailable';
  const today = new Date(now);
  const clock = `${two(at.getHours())}:${two(at.getMinutes())}`;
  if (dayOf(at) === dayOf(today)) return `Today, ${clock}`;
  if (dayOf(at) === dayOf(today, 1)) return `Yesterday, ${clock}`;
  return `${listDay(at, now)}, ${clock}`;
}

/** The same inside a sentence, where today is only its clock. */
export function clockTime(value: string | number, now = Date.now()): string {
  return listTime(value, now).replace(/^Today, /, '');
}
