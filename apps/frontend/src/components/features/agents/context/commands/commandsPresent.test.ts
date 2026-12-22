import { describe, expect, it } from 'vitest';

import { clip, cutoffLabel, statusTone } from './commandsPresent';

describe('cutoffLabel', () => {
  it('writes the server cutoff in the same units a reader checks', () => {
    expect(cutoffLabel(10_000)).toBe('10s');
    expect(cutoffLabel(60_000)).toBe('1m');
    expect(cutoffLabel(1_500)).toBe('1500ms');
  });
});

describe('clip', () => {
  it('keeps short text whole and marks clipped text', () => {
    expect(clip('abc', 10)).toBe('abc');
    expect(clip('abcdefghijkl', 5)).toBe('abcde…');
  });
});

describe('statusTone', () => {
  it('gives each state its own glyph', () => {
    const glyphs = (['running', 'completed', 'failed', 'unknown'] as const).map(
      (status) => statusTone(status).glyph,
    );
    expect(new Set(glyphs).size).toBe(4);
  });
});
