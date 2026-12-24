import { type Rule } from 'postcss';
import { describe, expect, it } from 'vitest';
import { AT_REST, glowFor, type Glow } from '@/lib/pageGlow';
import {
  AA,
  contrast,
  over,
  type Rgb,
  STYLESHEET,
  type Theme,
  themeColor,
  THEMES,
} from './colorTestSupport';

/** Text stands on the glow, so what it adds to the page's surface has to stay faint. */

const GRADIENT =
  /radial-gradient\( ?([\d.]+)% (\S+) at (\S+) (\S+), rgb\(var\((--[\w-]+)\)\), transparent ([\d.]+)% ?\)/g;

/** The property each place of a light is read from (`lib/pageGlow.ts`). */
const PLACES: Record<string, keyof Glow> = {
  'var(--ui-glow-x)': 'x',
  'var(--ui-glow-y)': 'y',
  'var(--ui-glow-reach)': 'reach',
  'var(--ui-glow-far-x)': 'farX',
  'var(--ui-glow-far-y)': 'farY',
};

interface Light {
  color: Rgb;
  alpha: number;
  radius: [number, number];
  centre: [number, number];
  end: number;
}

function declared(selector: string, property: string): string {
  let value = '';
  STYLESHEET.walkRules(selector, (rule: Rule) => {
    rule.walkDecls(property, (declaration) => {
      value = declaration.value;
    });
  });
  return value;
}

function lights(theme: Theme, glow: Glow): Light[] {
  const share = (value: string) =>
    (value in PLACES ? glow[PLACES[value]] : Number.parseFloat(value)) / 100;
  const image = declared('.ui-page-glow', 'background-image').replace(/\s+/g, ' ');
  return [...image.matchAll(GRADIENT)].map(([, rx, ry, x, y, token, end]) => {
    const [channels, alpha] = declared(theme === 'light' ? ':root' : '.dark', token).split('/');
    return {
      color: channels.trim().split(/\s+/).map(Number) as unknown as Rgb,
      alpha: Number(alpha),
      radius: [Number(rx) / 100, share(ry)],
      centre: [share(x), share(y)],
      end: Number(end) / 100,
    };
  });
}

/** `surface` under the glow at a point, in parts of the glow's own box. */
function groundAt(glow: Light[], surface: Rgb, x: number, y: number): Rgb {
  // The first image listed is painted last.
  return glow.reduceRight<Rgb>((ground, { color, alpha, radius, centre, end }) => {
    const distance = Math.hypot((x - centre[0]) / radius[0], (y - centre[1]) / radius[1]);
    return over(color, alpha * Math.max(0, 1 - distance / end), ground);
  }, surface);
}

describe('the glow at the top of a page', () => {
  const steps = (count: number) => Array.from({ length: count + 1 }, (_, step) => step / count);
  const places = steps(40).flatMap((across) => steps(4).map((down) => glowFor({ across, down })));

  it.each(THEMES)('leaves muted and accent text at AA wherever the pointer is, %s', (theme) => {
    const surface = themeColor(theme, 'surface');
    const least = { muted: Infinity, accent: Infinity };
    for (const place of [glowFor(AT_REST), ...places]) {
      const glow = lights(theme, place);
      expect(glow).toHaveLength(2);
      const grounds = steps(24).flatMap((x) => steps(12).map((y) => groundAt(glow, surface, x, y)));
      expect(grounds.some((ground) => contrast(ground, surface) > 1.02)).toBe(true);
      for (const ink of ['muted', 'accent'] as const) {
        const color = themeColor(theme, ink);
        least[ink] = Math.min(least[ink], ...grounds.map((ground) => contrast(color, ground)));
      }
    }
    expect(least.muted, `muted ${JSON.stringify(least)}`).toBeGreaterThanOrEqual(AA);
    expect(least.accent, `accent ${JSON.stringify(least)}`).toBeGreaterThanOrEqual(AA);
  });

  it('rests in the stylesheet where the script has it rest', () => {
    const initial: Record<string, string> = {};
    STYLESHEET.walkAtRules('property', (rule) => {
      rule.walkDecls('initial-value', (declaration) => {
        initial[`var(${rule.params})`] = declaration.value;
      });
    });
    for (const [name, part] of Object.entries(PLACES)) {
      expect(Number.parseFloat(initial[name])).toBeCloseTo(glowFor(AT_REST)[part], 5);
      expect(declared('.ui-page-glow', name.slice(4, -1))).toBe(initial[name]);
    }
  });
});
