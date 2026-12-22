import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import colors from 'tailwindcss/colors';
import { describe, expect, it } from 'vitest';
import config from '../../tailwind.config';
import { CHANGE_INK } from '@/components/features/agents/changeInks';
import {
  AA,
  classExpressions,
  contrast,
  hex,
  over,
  type Rgb,
  sources,
  splitClass,
  SRC,
  surfaces,
  type Theme,
  themeColorOrNull,
  THEMES,
} from './colorTestSupport';

/**
 * Errors and deletions are written in the error scale, Tailwind's `red` as the
 * config maps it, or in the error token. A red ink is checked against the
 * ground it is set on, as the components set both: this walks every class
 * expression that sets a red ink and reads each ink in each theme against
 * each fill the same expression sets for that theme and state. A fill set on
 * hover is read against the ink set on hover, or the resting ink if there is
 * none. An expression that sets no fill of its own is read against every
 * surface of its theme, the hovered row's included. A translucent fill is
 * blended over each surface. The steps that fell short before: red-600 text on
 * a hovered red-100 button (4.2:1) and the red-500 deletion counts (3.7:1).
 * The inks of a change, the counts of lines it adds and deletes and a file's
 * status, are read on every surface the same way; the green additions beside
 * the deletion counts were emerald-600 (3.8:1).
 */

type Paint = { dark: boolean; hover: boolean; color: string };

/** A red ink: a `red-*` step or the error token, with any opacity. */
const ERROR_INK = /^text-((?:red-\d+|status-error)(?:\/.+)?)$/;
/** Any palette step or status token as an ink, with any opacity. */
const PALETTE_INK = /^text-((?:[a-z]+-\d+|status-[a-z]+)(?:\/.+)?)$/;
/** What follows `bg-` when it sets no colour. */
const NOT_A_FILL =
  /^(?:gradient-.+|none|fixed|local|scroll|clip-.+|origin-.+|(?:no-)?repeat.*|cover|contain|auto|center|top|bottom|left.*|right.*|blend-.+|opacity-.+|\[url.+)$/;
/** A breakpoint or a media query: under either, the theme and the state stay as they are. */
const SCREEN = /^(?:(?:max-)?(?:sm|md|lg|xl|2xl)|(?:min|max)-\[[^\]]+\]|\[@media[^\]]*\])$/;
/** A colour's name and its opacity, as Tailwind spells them after the utility. */
const WITH_OPACITY = /^(.+?)(?:\/(?:(\d+)|\[(\d*\.?\d+)(%?)\]))?$/;
/** The config's palettes, then Tailwind's own, as the build resolves a colour class. */
const PALETTES = [config.theme.extend.colors, colors] as unknown as Record<
  string,
  string | Record<string, string> | undefined
>[];

/** The theme and state a class shows in, or null under any other variant. */
function stateOf(variants: string[]): { dark: boolean; hover: boolean } | null {
  const rest = variants.filter((variant) => !SCREEN.test(variant));
  const dark = rest.includes('dark');
  const states = rest.filter((variant) => variant !== 'dark');
  if (states.length > 1 || (states[0] && !/^(?:group-)?hover$/.test(states[0]))) return null;
  return { dark, hover: states.length === 1 };
}

/** The inks `ink` matches and the fills in `classes`, each with the theme and state it shows in. */
function paints(classes: string[], ink: RegExp): { inks: Paint[]; fills: Paint[] } {
  const inks: Paint[] = [];
  const fills: Paint[] = [];
  for (const name of classes) {
    const { variants, utility } = splitClass(name);
    const state = stateOf(variants);
    if (state === null) continue;
    const found = ink.exec(utility);
    const fill = /^bg-(.+)$/.exec(utility);
    if (found) inks.push({ ...state, color: found[1] });
    else if (fill && !NOT_A_FILL.test(fill[1])) fills.push({ ...state, color: fill[1] });
  }
  return { inks, fills };
}

/** The paints that show in `theme` and `hover`: a theme's own `dark:` ones outrank the rest. */
function showing(all: Paint[], theme: Theme, hover: boolean): Paint[] {
  const inState = all.filter((paint) => paint.hover === hover);
  const dark = inState.filter((paint) => paint.dark);
  if (theme === 'dark' && dark.length) return dark;
  return inState.filter((paint) => !paint.dark);
}

/** The `#rrggbb` a palette colour name stands for, such as `red-600` or `white`. */
function paletteColor(name: string): string | undefined {
  const [, palette, step] = /^([a-z]+)(?:-(\d+|light|dark))?$/.exec(name) ?? [];
  // Each palette is looked up by its own name: reading every one would wake
  // Tailwind's warnings about the palettes it renamed.
  const entry =
    palette === undefined
      ? undefined
      : PALETTES.find((palettes) => palettes[palette] !== undefined)?.[palette];
  if (typeof entry === 'string') return step === undefined ? entry : undefined;
  return entry?.[step ?? 'DEFAULT'];
}

/** The colour `name` paints in `theme`, opaque, or null for none of its own. */
function colorOf(theme: Theme, name: string): { color: Rgb; opacity: number } | null {
  const [, base, percent, fraction, unit] = WITH_OPACITY.exec(name) ?? [];
  if (base === 'transparent' || base === 'current' || base === 'inherit') return null;
  const value = paletteColor(base);
  const color = value?.startsWith('#') ? hex(value) : themeColorOrNull(theme, base);
  if (color === null) throw new Error(`no colour for ${name} in ${theme}`);
  const opacity = percent ? Number(percent) / 100 : Number(fraction ?? 1) / (unit ? 100 : 1);
  return { color, opacity: Math.min(opacity, 1) };
}

/** The grounds `fill` can show as in `theme`: itself, or blended over each surface. */
function groundsOf(theme: Theme, fill: Paint): [string, Rgb][] {
  const painted = colorOf(theme, fill.color);
  if (painted === null) return [];
  if (painted.opacity === 1) return [[`bg-${fill.color}`, painted.color]];
  return Object.entries(surfaces(theme)).map(([name, surface]) => [
    `bg-${fill.color} on ${name}`,
    over(painted.color, painted.opacity, surface),
  ]);
}

/** The grounds `fills` paint in `theme`, or every surface if they paint none. */
function grounds(theme: Theme, fills: Paint[]): [string, Rgb][] {
  const painted = fills.flatMap((fill) => groundsOf(theme, fill));
  return painted.length ? painted : Object.entries(surfaces(theme));
}

/** Each ink `classes` set in `theme`, with each ground it shows on. */
function pairs(
  classes: string[],
  theme: Theme,
  inkPattern: RegExp,
): { ink: Paint; on: [string, Rgb][] }[] {
  const { inks, fills } = paints(classes, inkPattern);
  const resting = showing(inks, theme, false);
  const hovered = showing(inks, theme, true);
  const restingFills = showing(fills, theme, false);
  const hoverFills = showing(fills, theme, true);
  const found = resting.map((ink) => ({ ink, on: grounds(theme, restingFills) }));
  // Under the pointer: the hover ink, or the resting one, on the hover fill.
  for (const ink of hovered.length ? hovered : resting) {
    if (hoverFills.length || hovered.length) {
      found.push({ ink, on: grounds(theme, hoverFills.length ? hoverFills : restingFills) });
    }
  }
  return found;
}

/** Each ink in `classes` (a red one, unless `inks` says) under AA on a ground it shows on. */
function underAA(classes: string[], inks: RegExp = ERROR_INK): string[] {
  return THEMES.flatMap((theme) =>
    pairs(classes, theme, inks).flatMap(({ ink, on }) => {
      const painted = colorOf(theme, ink.color);
      if (painted === null) return [];
      return on.flatMap(([name, ground]) => {
        const ratio = contrast(over(painted.color, painted.opacity, ground), ground);
        return ratio < AA ? [`${theme}: text-${ink.color} on ${name}, ${ratio.toFixed(2)}:1`] : [];
      });
    }),
  );
}

/**
 * Admin class expressions under AA that predate the error scale, named by file
 * and line: their pages' own changes were in flight when it changed. The admin
 * danger button's hover fill, the error at 20% over the muted or raised
 * ground, leaves its ink at 4.3:1, as the old red did. The list only shrinks.
 */
const ADMIN_PENDING = ['app/(agents)/admin/hosts/compute-ui.tsx:20'];

/** Every class expression in the app that sets a red ink, with where it is. */
function redExpressions(): { where: string; classes: string[] }[] {
  return sources().flatMap((path) =>
    classExpressions(readFileSync(join(SRC, path), 'utf8'))
      .filter(({ classes }) => classes.some((name) => ERROR_INK.test(splitClass(name).utility)))
      .map(({ line, classes }) => ({ where: `${path}:${line}`, classes })),
  );
}

describe('red inks', () => {
  it('reads every red ink at AA on the grounds it is set on, in both themes', () => {
    const expressions = redExpressions();
    // The walk finds the app's error text, so an empty pass means a broken walk.
    expect(expressions.length).toBeGreaterThan(100);
    const failing = expressions.filter(({ classes }) => underAA(classes).length);
    const listed = (where: string) => ADMIN_PENDING.includes(where);
    expect(
      failing
        .filter(({ where }) => !listed(where))
        .flatMap(({ where, classes }) => underAA(classes).map((failure) => `${where} ${failure}`)),
    ).toEqual([]);
    // Each admin expression listed is still under AA; a fixed one leaves the list.
    expect(
      ADMIN_PENDING.filter((where) => !failing.some((found) => found.where === where)),
    ).toEqual([]);
  });

  it('reads the inks of a change at AA on every surface, in both themes', () => {
    for (const [kind, ink] of Object.entries(CHANGE_INK)) {
      expect(underAA(ink.split(' '), PALETTE_INK), kind).toEqual([]);
    }
    // What the addition counts and a modified file's label were drawn in.
    for (const [ink, ratio] of [
      ['text-emerald-600', '3.77'],
      ['text-amber-600', '3.19'],
    ]) {
      expect(underAA([ink], PALETTE_INK)).toContain(`light: ${ink} on surface, ${ratio}:1`);
    }
  });

  it('finds a red ink under AA on its fill, its hover fill or a surface', () => {
    const at = (classes: string) => underAA(classes.split(' '));
    // With no `dark:` half, the classes show in dark mode too.
    expect(at('bg-red-50 text-red-600 hover:bg-red-100')).toEqual([
      'light: text-red-600 on bg-red-100, 4.21:1',
      'dark: text-red-600 on bg-red-100, 4.21:1',
    ]);
    expect(at('text-red-500 dark:text-red-400')).toEqual(
      ['surface', 'surface-raised', 'surface-muted', 'surface-hover'].map((name) =>
        expect.stringMatching(new RegExp(`^light: text-red-500 on ${name}, `)),
      ),
    );
    // A dark ink with no dark fill sits on the dark surfaces.
    expect(at('text-red-700 dark:text-red-700')).toContainEqual(
      expect.stringMatching(/^dark: text-red-700 on surface, /),
    );
    // The hover ink is read on the hover fill.
    expect(
      at(
        'text-muted hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-500/10 dark:hover:text-red-300',
      ),
    ).toEqual([]);
    // A light ink on its own dark fill, in both themes.
    expect(at('bg-red-950 text-red-100')).toEqual([]);
    // A translucent fill is blended over each surface.
    expect(at('bg-red-50 text-red-700 dark:bg-red-500/10 dark:text-red-400')).toEqual([]);
  });
});
