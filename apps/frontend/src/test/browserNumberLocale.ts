import { onTestFinished, vi } from 'vitest';

/**
 * Format numbers as a browser set to `locale` does when a page names no
 * language: `(1234).toLocaleString()` then reads `1.234` in German. The test
 * environment's own default is English, which would hide a page that forgets
 * to name one. Call it inside a test; it is undone when the test finishes.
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
