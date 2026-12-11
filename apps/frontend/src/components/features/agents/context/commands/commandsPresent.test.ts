import { describe, expect, it } from 'vitest';

import { clip, cutoffLabel, durationLabel, statusTone } from './commandsPresent';

describe('durationLabel', () => {
  it('renders a recorded duration at a readable scale', () => {
    expect(durationLabel(0)).toBe('0ms');
    expect(durationLabel(840)).toBe('840ms');
    expect(durationLabel(5_300)).toBe('5.3s');
    expect(durationLabel(14_000)).toBe('14s');
    expect(durationLabel(65_000)).toBe('1m05s');
    expect(durationLabel(11 * 60_000 + 45_000)).toBe('11m45s');
  });

  it('never turns a missing duration into zero', () => {
    expect(durationLabel(null)).toBeNull();
    expect(durationLabel(Number.NaN)).toBeNull();
    expect(durationLabel(-1)).toBeNull();
  });
});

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
