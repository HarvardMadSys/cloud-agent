import { onTestFinished, vi } from 'vitest';

/**
 * Report `platform` as `navigator.platform` for one test: "MacIntel" or "Win32". jsdom reports
 * none, which reads as not Apple.
 */
export function onPlatform(platform: string): void {
  const spy = vi.spyOn(navigator, 'platform', 'get').mockReturnValue(platform);
  onTestFinished(() => spy.mockRestore());
}
