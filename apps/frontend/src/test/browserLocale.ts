import { vi } from 'vitest';

const DATE_METHODS = ['toLocaleString', 'toLocaleDateString', 'toLocaleTimeString'] as const;

/**
 * Format dates as a browser set to `locale` does where a page names no language, which the test
 * environment's English default would hide. Undone by `vi.restoreAllMocks()`.
 */
export function setBrowserLocale(locale: string): void {
  for (const method of DATE_METHODS) {
    const format = Date.prototype[method] as (
      this: Date,
      locales?: Intl.LocalesArgument,
      options?: Intl.DateTimeFormatOptions,
    ) => string;
    vi.spyOn(Date.prototype, method).mockImplementation(function (
      this: Date,
      locales?: Intl.LocalesArgument,
      options?: Intl.DateTimeFormatOptions,
    ) {
      return format.call(this, locales ?? locale, options);
    });
  }
}
