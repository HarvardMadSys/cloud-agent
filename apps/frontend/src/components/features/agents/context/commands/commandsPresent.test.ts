import { describe, expect, it } from 'vitest';

import { clip, statusTone } from './commandsPresent';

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
