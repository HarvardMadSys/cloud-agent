// Colour arithmetic and source scanning shared by the focus, link, error and
// success colour tests. Nothing in the app imports it.
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';
import postcss from 'postcss';
import colors from 'tailwindcss/colors';
import config from '../../tailwind.config';

export const SRC = resolve(__dirname, '..');
export const GLOBALS = join(SRC, 'styles/globals.css');

export type Rgb = [number, number, number];
export type Theme = 'light' | 'dark';
export const THEMES = ['light', 'dark'] as const;

/** WCAG AA's least contrast for text (1.4.3). */
export const AA = 4.5;
/** The least contrast of a focus indicator or a link's underline (1.4.11). */
export const NON_TEXT = 3;

/** The rule that sets each theme's variables in globals.css. */
const THEME_RULE: Record<Theme, string> = { light: ':root', dark: '.dark' };

const linear = (value: number) => {
  const channel = value / 255;
  return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
};

/** A color's relative luminance, as WCAG defines it. */
function luminance(color: Rgb): number {
  const [red, green, blue] = color.map(linear);
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

/** The contrast of two colors, as WCAG defines it: from 1:1 to 21:1. */
export function contrast(one: Rgb, other: Rgb): number {
  const [lighter, darker] = [luminance(one), luminance(other)].sort((a, b) => b - a);
  return (lighter + 0.05) / (darker + 0.05);
}

/** A color's hue in OKLCH, in degrees: the angle at which people see hues apart. */
function hue(color: Rgb): number {
  const [red, green, blue] = color.map(linear);
  const l = Math.cbrt(0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue);
  const m = Math.cbrt(0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue);
  const s = Math.cbrt(0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue);
  const a = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
  const b = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
  return (Math.atan2(b, a) * 180) / Math.PI;
}

/** How far apart two hues are, the short way round. */
export function hueDistance(one: Rgb, other: Rgb): number {
  const apart = Math.abs(hue(one) - hue(other)) % 360;
  return Math.min(apart, 360 - apart);
}

/** `color` at `opacity` over `ground`, as the browser blends them. */
export const over = (color: Rgb, opacity: number, ground: Rgb): Rgb =>
  color.map((value, index) => value * opacity + ground[index] * (1 - opacity)) as Rgb;

/** A `#rrggbb` color as RGB. */
export const hex = (value: string): Rgb =>
  [1, 3, 5].map((at) => Number.parseInt(value.slice(at, at + 2), 16)) as Rgb;

/** globals.css as written, for the variables each theme sets. */
export const STYLESHEET = postcss.parse(readFileSync(GLOBALS, 'utf8'));

/** The theme's `--ui-<name>` color in globals.css, or null if it sets none. */
export function themeColorOrNull(theme: Theme, name: string): Rgb | null {
  const values: string[] = [];
  STYLESHEET.walkRules(THEME_RULE[theme], (rule) => {
    rule.walkDecls(`--ui-${name}`, (declaration) => {
      values.push(declaration.value);
    });
  });
  const color = values.at(-1)?.split(' ').map(Number) ?? [];
  return color.length === 3 && !color.some(Number.isNaN) ? (color as Rgb) : null;
}

/** The theme's `--ui-<name>` color in globals.css. */
export function themeColor(theme: Theme, name: string): Rgb {
  const color = themeColorOrNull(theme, name);
  if (color === null) throw new Error(`globals.css sets no ${theme} --ui-${name} color`);
  return color;
}

/** Every ground the app paints a panel, a row or a field with, in `theme`. */
export function surfaces(theme: Theme): Record<string, Rgb> {
  const names = ['surface', 'surface-raised', 'surface-muted', 'surface-hover'];
  return Object.fromEntries(names.map((name) => [name, themeColor(theme, name)]));
}

/** Every source file of the app, tests aside, relative to `src`. */
export function sources(directory = SRC): string[] {
  return readdirSync(directory).flatMap((name) => {
    const path = join(directory, name);
    if (statSync(path).isDirectory()) return sources(path);
    if (!/\.tsx?$/.test(name) || /\.test\.tsx?$/.test(name)) return [];
    return [relative(SRC, path)];
  });
}

/** A class as Tailwind reads it: its variants, split at colons outside brackets, its utility. */
export function splitClass(name: string): { variants: string[]; utility: string } {
  const parts = name.match(/(?:\[[^\]]*\]|[^:])+/g) ?? [];
  const utility = (parts.pop() ?? '').replace(/^!/, '');
  return { variants: parts, utility };
}

/** A quoted string on one line, or a template literal with its `${...}` holes. */
const LITERAL = /'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`/g;
/** A literal or a comment, whichever starts first, so neither hides inside the other. */
const LITERAL_OR_COMMENT = new RegExp(`${LITERAL.source}|//[^\\n]*|/\\*[\\s\\S]*?\\*/`, 'g');
/** The start of an expression that composes one class list from its pieces. */
const OPENER = /\bclassName=\{|\b(?:cn|clsx)\(/g;

/** Every character but a line break as a space, so offsets and line numbers stay. */
const blank = (text: string) => text.replace(/[^\n]/g, ' ');

/** `source` with its comments blanked, its literals kept. */
export const withoutComments = (source: string) =>
  source.replace(LITERAL_OR_COMMENT, (found) => (found.startsWith('/') ? blank(found) : found));

/** Just past the bracket that closes the one at `open`, in code with its literals blank. */
function closing(code: string, open: number): number {
  let depth = 0;
  for (let index = open; index < code.length; index += 1) {
    if (code[index] === '{' || code[index] === '(') depth += 1;
    else if (code[index] === '}' || code[index] === ')') depth -= 1;
    if (depth === 0) return index + 1;
  }
  return code.length;
}

/**
 * Each class expression in `source` with its line: a quoted string, a
 * template literal with the strings in its holes, or a whole `className={...}`
 * expression or `cn(...)` or `clsx(...)` call. Comments are none. Classes are
 * the words between spaces and quotes.
 */
export function classExpressions(source: string): { line: number; classes: string[] }[] {
  const code = withoutComments(source);
  const bare = code.replace(LITERAL, blank);
  const spans = [...code.matchAll(LITERAL)].map((found) => [
    found.index,
    found.index + found[0].length,
  ]);
  for (const found of bare.matchAll(OPENER)) {
    spans.push([found.index, closing(bare, found.index + found[0].length - 1)]);
  }
  return spans.map(([start, end]) => ({
    line: code.slice(0, start).split('\n').length,
    classes: code
      .slice(start, end)
      .split(/[\s'"`]+/)
      .filter(Boolean),
  }));
}

type Paint = { dark: boolean; hover: boolean; color: string };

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

/** Each ink in `classes` that `inks` matches under AA on a ground it shows on, in either theme. */
export function inksUnderAA(classes: string[], inks: RegExp): string[] {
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

/** Every class expression in the app that sets an ink `inks` matches, with where it is. */
export function inkExpressions(inks: RegExp): { where: string; classes: string[] }[] {
  return sources().flatMap((path) =>
    classExpressions(readFileSync(join(SRC, path), 'utf8'))
      .filter(({ classes }) => classes.some((name) => inks.test(splitClass(name).utility)))
      .map(({ line, classes }) => ({ where: `${path}:${line}`, classes })),
  );
}
