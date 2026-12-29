// Colour arithmetic and class scanning shared by the colour tests.
import { readdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import postcss, { type Root } from 'postcss';
import tailwindcss from 'tailwindcss';
import colors from 'tailwindcss/colors';
import config from '../../../tailwind.config';

export const SRC = resolve(__dirname, '../..');

export const read = (path: string) => readFileSync(join(SRC, path), 'utf8');

/** The styles of every page: `globals.css` with the files it imports in their places. */
export const GLOBAL_CSS = read('design/globals.css').replace(
  /^@import '(?:tailwindcss\/(\w+)|\.\/([\w/-]+\.css))';$/gm,
  (_, part: string | undefined, file: string) =>
    part ? `@tailwind ${part};` : read(`design/${file}`),
);

export type Rgb = [number, number, number];
export type Theme = 'light' | 'dark';
export const THEMES = ['light', 'dark'] as const;

/** WCAG 1.4.3. */
export const AA = 4.5;
/** WCAG 1.4.11. */
export const NON_TEXT = 3;

const THEME_RULE: Record<Theme, string> = { light: ':root', dark: '.dark' };

const linear = (value: number) => {
  const channel = value / 255;
  return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
};

function luminance(color: Rgb): number {
  const [red, green, blue] = color.map(linear);
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

export function contrast(one: Rgb, other: Rgb): number {
  const [lighter, darker] = [luminance(one), luminance(other)].sort((a, b) => b - a);
  return (lighter + 0.05) / (darker + 0.05);
}

type Lab = [number, number, number];

function oklab([red, green, blue]: number[]): Lab {
  const l = Math.cbrt(0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue);
  const m = Math.cbrt(0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue);
  const s = Math.cbrt(0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ];
}

/** Machado, Oliveira and Fernandes (2009), at full strength, on linear light. */
const RED_GREEN_BLIND = [
  [
    [0.152286, 1.052583, -0.204868],
    [0.114503, 0.786281, 0.099216],
    [-0.003882, -0.048116, 1.051998],
  ],
  [
    [0.367322, 0.860646, -0.227968],
    [0.280085, 0.672501, 0.047413],
    [-0.01182, 0.04294, 0.968881],
  ],
];

const apart = (one: number[], other: number[]) => {
  const [a, b] = [oklab(one), oklab(other)];
  return 100 * Math.hypot(...a.map((value, index) => value - b[index]));
};

/** How different two colours look: the OKLab distance times 100. */
export const distance = (one: Rgb, other: Rgb) => apart(one.map(linear), other.map(linear));

/** The same to a reader with red-green colour blindness, the worse of its two kinds. */
export function redGreenBlindDistance(one: Rgb, other: Rgb): number {
  const kinds = RED_GREEN_BLIND.map((matrix) => {
    const seen = (color: Rgb) => {
      const light = color.map(linear);
      return matrix.map((row) =>
        Math.min(
          1,
          Math.max(
            0,
            row.reduce((sum, part, index) => sum + part * light[index], 0),
          ),
        ),
      );
    };
    return apart(seen(one), seen(other));
  });
  return Math.min(...kinds);
}

/** OKLCH hue in degrees. */
function hue(color: Rgb): number {
  const [, a, b] = oklab(color.map(linear));
  return (Math.atan2(b, a) * 180) / Math.PI;
}

export function hueDistance(one: Rgb, other: Rgb): number {
  const apart = Math.abs(hue(one) - hue(other)) % 360;
  return Math.min(apart, 360 - apart);
}

export const over = (color: Rgb, opacity: number, ground: Rgb): Rgb =>
  color.map((value, index) => value * opacity + ground[index] * (1 - opacity)) as Rgb;

export const hex = (value: string): Rgb => {
  const digits = value.length === 4 ? value.replace(/[^#]/g, '$&$&') : value;
  return [1, 3, 5].map((at) => Number.parseInt(digits.slice(at, at + 2), 16)) as Rgb;
};

export const STYLESHEET = postcss.parse(GLOBAL_CSS);

/** The theme's `--ui-<name>` color, or null if it sets none. */
export function themeColorOrNull(theme: Theme, name: string): Rgb | null {
  const values: string[] = [];
  STYLESHEET.walkRules((rule) => {
    if (!rule.selectors.includes(THEME_RULE[theme])) return;
    rule.walkDecls(`--ui-${name}`, (declaration) => {
      values.push(declaration.value);
    });
  });
  const alias = /^var\(--ui-([\w-]+)\)$/.exec(values.at(-1) ?? '')?.[1];
  if (alias) return themeColorOrNull(theme, alias);
  const color = values.at(-1)?.split(' ').map(Number) ?? [];
  return color.length === 3 && !color.some(Number.isNaN) ? (color as Rgb) : null;
}

export function themeColor(theme: Theme, name: string): Rgb {
  const color = themeColorOrNull(theme, name);
  if (color === null) throw new Error(`tokens/colors.css sets no ${theme} --ui-${name} color`);
  return color;
}

export function surfaces(theme: Theme): Record<string, Rgb> {
  const names = ['surface', 'surface-raised', 'surface-muted', 'surface-hover'];
  return Object.fromEntries(names.map((name) => [name, themeColor(theme, name)]));
}

export const sources = (pattern = /\.tsx?$/): string[] =>
  (readdirSync(SRC, { recursive: true }) as string[]).filter(
    (path) => pattern.test(path) && !/\.test\.tsx?$/.test(path),
  );

export async function compiled(classes: string): Promise<Root> {
  const content = [{ raw: `<p class="${classes}">`, extension: 'html' }];
  const result = await postcss([tailwindcss({ ...config, content })]).process(GLOBAL_CSS, {
    from: join(SRC, 'design/globals.css'),
  });
  return result.root;
}

/** A class as Tailwind reads it, split at colons outside brackets. */
export function splitClass(name: string): { variants: string[]; utility: string } {
  const parts = name.match(/(?:\[[^\]]*\]|[^:])+/g) ?? [];
  const utility = (parts.pop() ?? '').replace(/^!/, '');
  return { variants: parts, utility };
}

/** A quoted string on one line, or a template literal with its `${...}` holes. */
export const LITERAL = /'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`/g;
/** Whichever starts first, so neither hides inside the other. */
const LITERAL_OR_COMMENT = new RegExp(`${LITERAL.source}|//[^\\n]*|/\\*[\\s\\S]*?\\*/`, 'g');
/** The start of an expression that composes one class list from its pieces. */
const OPENER = /\bclassName=\{|\b(?:cn|clsx)\(/g;

/** Keeps offsets and line numbers. */
export const blank = (text: string) => text.replace(/[^\n]/g, ' ');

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
 * Each class expression in `source`: a quoted string, a template literal with the strings in its
 * holes, or a whole `className={...}`, `cn(...)` or `clsx(...)`.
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
/** A breakpoint or a media query, which changes neither the theme nor the state. */
export const SCREEN = /^(?:(?:max-)?(?:sm|md|lg|xl|2xl)|(?:min|max)-\[[^\]]+\]|\[@media[^\]]*\])$/;
const WITH_OPACITY = /^(.+?)(?:\/(?:(\d+)|\[(\d*\.?\d+)(%?)\]))?$/;
/** The config's palettes come first, as in the build. */
const PALETTES = [config.theme.extend.colors, colors] as unknown as Record<
  string,
  string | Record<string, string> | undefined
>[];

/** Null under any variant but `dark` and `hover`. */
function stateOf(variants: string[]): { dark: boolean; hover: boolean } | null {
  const rest = variants.filter((variant) => !SCREEN.test(variant));
  const dark = rest.includes('dark');
  const states = rest.filter((variant) => variant !== 'dark');
  if (states.length > 1 || (states[0] && !/^(?:group-)?hover$/.test(states[0]))) return null;
  return { dark, hover: states.length === 1 };
}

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

/** A theme's own `dark:` paints outrank the rest. */
function showing(all: Paint[], theme: Theme, hover: boolean): Paint[] {
  const inState = all.filter((paint) => paint.hover === hover);
  const dark = inState.filter((paint) => paint.dark);
  if (theme === 'dark' && dark.length) return dark;
  return inState.filter((paint) => !paint.dark);
}

function paletteColor(name: string): string | undefined {
  const [, palette, step] = /^([a-z]+)(?:-(\d+|light|dark))?$/.exec(name) ?? [];
  // Looked up by name: reading every palette would wake Tailwind's warnings about renamed ones.
  const entry = PALETTES.find((palettes) => palettes[palette] !== undefined)?.[palette];
  if (typeof entry === 'string') return step === undefined ? entry : undefined;
  return entry?.[step ?? 'DEFAULT'];
}

export function colorOf(theme: Theme, name: string): { color: Rgb; opacity: number } | null {
  const [, base, percent, fraction, unit] = WITH_OPACITY.exec(name) ?? [];
  if (base === 'transparent' || base === 'current' || base === 'inherit') return null;
  const value = paletteColor(base);
  const variable = /var\(--ui-([\w-]+)\)/.exec(value ?? '')?.[1];
  const color = value?.startsWith('#') ? hex(value) : themeColorOrNull(theme, variable ?? base);
  if (color === null) throw new Error(`no colour for ${name} in ${theme}`);
  const opacity = percent ? Number(percent) / 100 : Number(fraction ?? 1) / (unit ? 100 : 1);
  return { color, opacity: Math.min(opacity, 1) };
}

/** The grounds `fill` can show as: itself, or blended over each surface. */
function groundsOf(theme: Theme, fill: Paint): [string, Rgb][] {
  const painted = colorOf(theme, fill.color);
  if (painted === null) return [];
  if (painted.opacity === 1) return [[`bg-${fill.color}`, painted.color]];
  return Object.entries(surfaces(theme)).map(([name, surface]) => [
    `bg-${fill.color} on ${name}`,
    over(painted.color, painted.opacity, surface),
  ]);
}

function grounds(theme: Theme, fills: Paint[]): [string, Rgb][] {
  const painted = fills.flatMap((fill) => groundsOf(theme, fill));
  return painted.length ? painted : Object.entries(surfaces(theme));
}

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

export function inkExpressions(inks: RegExp): { where: string; classes: string[] }[] {
  return sources().flatMap((path) =>
    classExpressions(read(path))
      .filter(({ classes }) => classes.some((name) => inks.test(splitClass(name).utility)))
      .map(({ line, classes }) => ({ where: `${path}:${line}`, classes })),
  );
}
