import { type Rule } from 'postcss';
import { describe, expect, it } from 'vitest';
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
  /radial-gradient\(([\d.]+)% ([\d.]+)% at ([\d.]+)% (-?[\d.]+)%, rgb\(var\((--[\w-]+)\)\), transparent ([\d.]+)%\)/g;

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

function lights(theme: Theme): Light[] {
  const image = declared('.ui-page-glow', 'background-image').replace(/\s+/g, ' ');
  return [...image.matchAll(GRADIENT)].map(([, rx, ry, x, y, token, end]) => {
    const [channels, alpha] = declared(theme === 'light' ? ':root' : '.dark', token).split('/');
    return {
      color: channels.trim().split(/\s+/).map(Number) as unknown as Rgb,
      alpha: Number(alpha),
      radius: [Number(rx) / 100, Number(ry) / 100],
      centre: [Number(x) / 100, Number(y) / 100],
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
  it('leaves muted and accent text at AA wherever it falls', () => {
    const steps = Array.from({ length: 41 }, (_, step) => step / 40);
    for (const theme of THEMES) {
      const glow = lights(theme);
      expect(glow).toHaveLength(2);
      const surface = themeColor(theme, 'surface');
      const grounds = steps.flatMap((x) => steps.map((y) => groundAt(glow, surface, x, y)));
      expect(grounds.some((ground) => contrast(ground, surface) > 1.02)).toBe(true);
      for (const ink of ['muted', 'accent']) {
        const color = themeColor(theme, ink);
        const least = Math.min(...grounds.map((ground) => contrast(color, ground)));
        expect(least, `${theme}, ${ink}`).toBeGreaterThanOrEqual(AA);
      }
    }
  });
});
