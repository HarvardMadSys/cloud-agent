// Shared caches for `Intl` formatters, which are far more expensive to construct than to invoke.
// Formatters pinned to an explicit `timeZone` (such as `UTC`) live for the page's lifetime.
// Local-timezone date formatters clear on the next microtask so a browser timezone change is
// picked up without rebuilding the formatter for every row in a render.

const numberFormats = new Map<string, Intl.NumberFormat>();
const zonedDateTimeFormats = new Map<string, Intl.DateTimeFormat>();
const localDateTimeFormats = new Map<string, Intl.DateTimeFormat>();
const relativeTimeFormats = new Map<string, Intl.RelativeTimeFormat>();
const listFormats = new Map<string, Intl.ListFormat>();

/** A cached `Intl.NumberFormat` for `(locale, key)`. Pass distinct `key`s for distinct options. */
export function cachedNumberFormat(
  locale: string,
  key = '',
  options?: Intl.NumberFormatOptions,
): Intl.NumberFormat {
  const cacheKey = `${locale}\0${key}`;
  const kept = numberFormats.get(cacheKey);
  if (kept) return kept;
  const made = new Intl.NumberFormat(locale, options);
  numberFormats.set(cacheKey, made);
  return made;
}

/**
 * A cached `Intl.DateTimeFormat` for `(locale, key)`.
 *
 * When `options.timeZone` is set the formatter is kept across tasks; otherwise it is cleared on
 * the next microtask so a timezone change never reads from a stale formatter.
 */
export function cachedDateTimeFormat(
  locale: string,
  key: string,
  options: Intl.DateTimeFormatOptions,
): Intl.DateTimeFormat {
  const store = options.timeZone === undefined ? localDateTimeFormats : zonedDateTimeFormats;
  const cacheKey = `${locale}\0${key}\0${options.timeZone ?? ''}`;
  const kept = store.get(cacheKey);
  if (kept) return kept;
  const made = new Intl.DateTimeFormat(locale, options);
  if (store === localDateTimeFormats && store.size === 0) {
    queueMicrotask(() => localDateTimeFormats.clear());
  }
  store.set(cacheKey, made);
  return made;
}

/** A cached `Intl.RelativeTimeFormat` for `(locale, key)`. */
export function cachedRelativeTimeFormat(
  locale: string,
  key: string,
  options: Intl.RelativeTimeFormatOptions,
): Intl.RelativeTimeFormat {
  const cacheKey = `${locale}\0${key}`;
  const kept = relativeTimeFormats.get(cacheKey);
  if (kept) return kept;
  const made = new Intl.RelativeTimeFormat(locale, options);
  relativeTimeFormats.set(cacheKey, made);
  return made;
}

/** A cached `Intl.ListFormat` for `(locale, key)`. */
export function cachedListFormat(
  locale: string,
  key: string,
  options: Intl.ListFormatOptions,
): Intl.ListFormat {
  const cacheKey = `${locale}\0${key}`;
  const kept = listFormats.get(cacheKey);
  if (kept) return kept;
  const made = new Intl.ListFormat(locale, options);
  listFormats.set(cacheKey, made);
  return made;
}
