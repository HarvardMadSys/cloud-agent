import { onTestFinished, vi } from 'vitest';

/**
 * Format numbers as a browser set to `locale` does where a page names no language, which the test
 * environment's English default would hide. Undone when the test finishes.
 */
export function setBrowserNumberLocale(locale: string): void {
  const format = Number.prototype.toLocaleString;
  const spy = vi.spyOn(Number.prototype, 'toLocaleString').mockImplementation(function (
    this: number,
    locales?: Intl.LocalesArgument,
    options?: Intl.NumberFormatOptions,
  ) {
    return format.call(this, locales ?? locale, options);
  });
  onTestFinished(() => spy.mockRestore());
}
