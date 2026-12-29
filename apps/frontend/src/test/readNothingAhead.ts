import { afterEach, beforeEach } from 'vitest';

/**
 * The task list reads no conversation ahead in this file's tests, as for a reader whose browser
 * saves data. It would once the browser is idle, which here is one second after the list shows: a
 * test that a busy machine slows down that much would send reads that it neither mocks nor counts.
 */
export function readNothingAhead() {
  beforeEach(() => {
    Object.defineProperty(navigator, 'connection', {
      configurable: true,
      value: { saveData: true },
    });
  });
  afterEach(() => {
    Reflect.deleteProperty(navigator, 'connection');
  });
}
