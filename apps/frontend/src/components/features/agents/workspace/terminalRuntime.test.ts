// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import { loadTerminalRuntime } from './terminalRuntime';

describe('loadTerminalRuntime', () => {
  it('hands every caller the same load', async () => {
    const first = loadTerminalRuntime();
    const second = loadTerminalRuntime();

    expect(first).toBe(second);
    await expect(first).resolves.toHaveLength(2);
  });
});
