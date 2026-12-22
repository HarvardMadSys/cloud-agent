import { act } from '@testing-library/react';
import { onTestFinished, vi } from 'vitest';

/** Holds what is asked for the next frame until the returned function runs one. */
export function holdFrames(): () => Promise<void> {
  let waiting = new Map<number, FrameRequestCallback>();
  let id = 0;
  const asked = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((callback) => {
    id += 1;
    waiting.set(id, callback);
    return id;
  });
  const cancelled = vi.spyOn(window, 'cancelAnimationFrame').mockImplementation((handle) => {
    waiting.delete(handle);
  });
  onTestFinished(() => {
    asked.mockRestore();
    cancelled.mockRestore();
  });
  return () =>
    act(async () => {
      const due = waiting;
      waiting = new Map();
      for (const callback of due.values()) callback(performance.now());
    });
}
