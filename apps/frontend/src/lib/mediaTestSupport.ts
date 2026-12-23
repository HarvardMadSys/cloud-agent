import { vi } from 'vitest';

/** A window whose media queries match as `matches` says; `vi.unstubAllGlobals` takes it away. */
export function stubMedia(matches: (query: string) => boolean): void {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: matches(query),
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}
