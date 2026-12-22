import { describe, expect, it } from 'vitest';
import { read, sources } from './colorTestSupport';

/**
 * Fails on a light-ground utility with no `dark:` counterpart for the same property in the same
 * class run: text or a border that vanishes in dark mode.
 */

const LIGHT_GROUND =
  /^(?:[a-z-]+:)*(?:bg|text|border|divide|ring|placeholder:text|from|via|to)-(?:white|black|gray-\d+|slate-\d+|zinc-\d+|neutral-\d+|(?:red|amber|emerald|blue|indigo|cyan|purple|rose|green|yellow)-(?:50|100|200|300|600|700|800|900)|crimson(?:-dark)?)(?:\/\[?[\d.]+\]?)?$/;

/**
 * Surfaces already dark in light mode (a code well, a log pane, an inverted button), whose light
 * ink is deliberate.
 */
const INVERTED_SURFACE =
  /(?:^|\s)bg-(?:black|gray-(?:900|950)|red-950|slate-900)(?:\/\S+)?(?=\s|$)/;

function isNeutral(token: string): boolean {
  if (token.includes('crimson')) return true;
  if (/^(?:focus|focus-visible|focus-within):/.test(token)) return true;
  // White at half opacity or less is an overlay on a coloured ground, not a surface.
  if (/^border-t-white$/.test(token)) return true;
  const overlay = /^(?:bg|border|border-t)-white\/(\d+)$/.exec(token);
  if (overlay && Number(overlay[1]) <= 50) return true;
  return ['text-white', 'bg-transparent', 'border-transparent', 'text-transparent'].includes(token);
}

function propertyOf(token: string): string {
  const parts = token.split(':');
  const base = parts[parts.length - 1];
  const variants = parts.slice(0, -1).join(':');
  const prefix = ['bg-', 'text-', 'border-', 'divide-', 'ring-', 'from-', 'via-', 'to-'].find((p) =>
    base.startsWith(p),
  );
  return `${variants}|${prefix ?? base}`;
}

/** Quoted strings and the literal segments of template literals. */
function classRuns(source: string): string[] {
  const runs: string[] = [];
  for (const match of source.matchAll(/(['"])((?:[^'"\\\n]|\\.)*?)\1/g)) runs.push(match[2]);
  for (const match of source.matchAll(/`((?:[^`\\]|\\.)*)`/gs)) {
    const body = match[1];
    let index = 0;
    while (index < body.length) {
      const hole = body.indexOf('${', index);
      if (hole === -1) {
        runs.push(body.slice(index));
        break;
      }
      runs.push(body.slice(index, hole));
      let depth = 1;
      let cursor = hole + 2;
      while (cursor < body.length && depth > 0) {
        if (body[cursor] === '{') depth += 1;
        else if (body[cursor] === '}') depth -= 1;
        cursor += 1;
      }
      index = cursor;
    }
  }
  return runs;
}

function gapsIn(file: string): string[] {
  const source = read(file);
  const gaps: string[] = [];
  for (const run of classRuns(source)) {
    const tokens = run.split(/\s+/).filter(Boolean);
    if (!tokens.some((token) => LIGHT_GROUND.test(token))) continue;
    if (INVERTED_SURFACE.test(run)) continue;
    const covered = new Set(
      tokens.filter((t) => t.startsWith('dark:')).map((t) => propertyOf(t.slice(5))),
    );
    for (const token of tokens) {
      if (token.startsWith('dark:') || isNeutral(token)) continue;
      if (!LIGHT_GROUND.test(token)) continue;
      if (covered.has(propertyOf(token))) continue;
      gaps.push(`${file}: "${token}" in \`${run.trim().slice(0, 90)}\``);
    }
  }
  return gaps;
}

describe('dark mode coverage', () => {
  it('gives every light-ground utility a dark counterpart', () => {
    const gaps = sources().flatMap(gapsIn);
    expect(gaps).toEqual([]);
  });
});
