import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';
import postcss, { type Root } from 'postcss';
import tailwindcss from 'tailwindcss';
import colors from 'tailwindcss/colors';
import { describe, expect, it } from 'vitest';
import config from '../../tailwind.config';

/**
 * Muted text is `text-muted`, which reads at WCAG AA on both grounds: 5.3:1
 * on white and 6.9:1 on the dark surface. The pair it replaced,
 * `text-gray-400` with `dark:text-gray-500`, measured 2.5:1 and 3.7:1, under
 * AA's 4.5:1 in both themes, and in light mode under the 3:1 an icon needs.
 * A base `text-gray-400` is under AA in light mode whatever its dark half: the
 * turn footer's "not measured" dash paired it with `dark:text-gray-600`, 2.5:1
 * and 2.3:1. Placeholder text is text, and `placeholder:text-gray-400` is as
 * faint; `placeholder:text-muted` follows the theme with no `dark:` half.
 * A placeholder with no class of its own gets the same ink from globals.css,
 * where Tailwind's preflight would give it gray-400.
 *
 * Nothing about writing these warns you, so this walks the source for text or
 * a placeholder in a gray under AA on its theme's surface, one class
 * expression at a time: a class list that `cn()` or Prettier spreads over
 * lines is still one list, and two lists on one line are still two. The
 * contrast is computed from the palette and the theme's variables. On white,
 * every gray lighter than 500 is under AA: stepping 400 down to 300 only
 * makes it fainter. On the dark surface, every `dark:` gray of 500 or darker
 * is under AA too, and beside `text-muted` or `placeholder:text-muted` such
 * a half outranks the token in dark mode. A list that paints its own fill
 * against its theme, dark in light mode as a code well does or light in dark
 * mode as the inverted button does, is exempt, since its ink is meant for
 * that fill; so are the decorative marks `DECORATIVE` names, which AA does
 * not cover.
 *
 * A class is read as Tailwind reads it. Neither the `!` modifier nor a
 * breakpoint or media query changes its color or ground, `zinc` is the
 * config's `gray` under its own name, an opacity fades the gray onto the
 * ground, and Tailwind 3's `placeholder-gray-400` is a placeholder color too.
 * A stylesheet's `@apply` is a class list like any other.
 *
 * The muted ink itself sits on more than the page: the sidebar and the
 * composer's footer are `surface-muted`, a card is `surface-raised`, and a
 * hovered row is `surface-hover`. It reads at AA on each, in both themes, with
 * little to spare on the light hover ground (4.6:1), so any opacity on it
 * drops it under AA somewhere: the sidebar's timestamps at 80% were 3.4:1.
 * `text-muted` therefore takes no opacity.
 *
 * Secondary text is also no smaller than 12px. Under that, only the badges and
 * glyphs `SMALL` names may go, each sized to the box it sits in, and the home
 * page's pictures of the product, which draw the app at a reduced scale and
 * are hidden from assistive technology.
 *
 * The muted ink is the tertiary of three. Between it and the foreground is the
 * secondary ink, `text-secondary`, for descriptions, labels, table cells and
 * menu items; it reads at AA on every ground the muted ink does, darker than
 * the muted ink and lighter than the foreground in both themes, and each
 * theme's sits the same step from its foreground.
 */

const SRC = resolve(__dirname, '..');
const GLOBALS = join(SRC, 'styles/globals.css');

type Rgb = [number, number, number];
type Theme = 'light' | 'dark';

/** WCAG AA's least contrast for text (1.4.3). */
const AA = 4.5;
/** The rule that sets each theme's variables in globals.css. */
const THEME_RULE: Record<Theme, string> = { light: ':root', dark: '.dark' };
/** The app's neutral palette, as the config maps it. */
const GRAY: Record<string, string> = config.theme.extend.colors.gray;

/** A color's relative luminance, as WCAG defines it. */
function luminance(color: Rgb): number {
  const [red, green, blue] = color.map((value) => {
    const channel = value / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

/** The contrast of two colors, as WCAG defines it: from 1:1 to 21:1. */
function contrast(one: Rgb, other: Rgb): number {
  const [lighter, darker] = [luminance(one), luminance(other)].sort((a, b) => b - a);
  return (lighter + 0.05) / (darker + 0.05);
}

/** `color` at `opacity` over `ground`, as the browser blends them. */
const over = (color: Rgb, opacity: number, ground: Rgb): Rgb =>
  color.map((value, index) => value * opacity + ground[index] * (1 - opacity)) as Rgb;

/** A `#rrggbb` color as RGB. */
const hex = (value: string): Rgb =>
  [1, 3, 5].map((at) => Number.parseInt(value.slice(at, at + 2), 16)) as Rgb;

/** globals.css as written, for the variables each theme sets. */
const STYLESHEET = postcss.parse(readFileSync(GLOBALS, 'utf8'));

/** The theme's `--ui-<name>` color in globals.css. */
function themeColor(theme: Theme, name: string): Rgb {
  const values: string[] = [];
  STYLESHEET.walkRules(THEME_RULE[theme], (rule) => {
    rule.walkDecls(`--ui-${name}`, (declaration) => {
      values.push(declaration.value);
    });
  });
  const color = values.at(-1)?.split(' ').map(Number) ?? [];
  if (color.length !== 3 || color.some(Number.isNaN)) {
    throw new Error(`globals.css sets no ${theme} --ui-${name} color`);
  }
  return color as Rgb;
}

/** The ground text sits on in each theme, unless its own class list paints another. */
const SURFACE: Record<Theme, Rgb> = {
  light: themeColor('light', 'surface'),
  dark: themeColor('dark', 'surface'),
};

/** globals.css as the build compiles it: Tailwind's preflight, then the base layer. */
async function compiledGlobals(): Promise<Root> {
  // One class to emit, so that Tailwind does not warn of a content with none.
  const content = [{ raw: '<input class="placeholder:text-muted">', extension: 'html' }];
  const result = await postcss([tailwindcss({ ...config, content })]).process(
    readFileSync(GLOBALS, 'utf8'),
    { from: GLOBALS },
  );
  return result.root;
}

/**
 * What a field's placeholder sits on in `theme`: the surfaces, which a field
 * filled with `bg-surface`, with white or gray-900, or with nothing shows, and
 * the grays a few fields fill themselves with besides (a read-only field's
 * gray-50, the archive settings' gray-950 in dark mode).
 */
function fieldGrounds(theme: Theme): Rgb[] {
  const surfaces = ['surface', 'surface-raised', 'surface-muted'].map((name) =>
    themeColor(theme, name),
  );
  return [...surfaces, hex(GRAY[theme === 'light' ? '50' : '950'])];
}

const PAIR = ['text-gray-400', 'dark:text-gray-500'];
/** The app's neutral palette under both its names: the config maps `gray` to zinc. */
const NEUTRAL: Record<string, Record<string, string>> = { gray: GRAY, zinc: colors.zinc };
/**
 * A neutral text or placeholder color, the utility of a class once its
 * variants are gone: its palette, its step, and any opacity, as a percentage
 * or as an arbitrary fraction or percentage.
 */
const NEUTRAL_INK = /^(?:text|placeholder)-(gray|zinc)-(\d+)(?:\/(\d+)|\/\[(\d*\.?\d+)(%?)\])?$/;
/** A breakpoint or a media query: under either, the theme and its ground stay as they are. */
const SCREEN = /^(?:(?:max-)?(?:sm|md|lg|xl|2xl)|(?:min|max)-\[[^\]]+\]|\[@media[^\]]*\])$/;
/**
 * A fill a class list may paint itself against its theme: one dark enough for
 * any light gray in light mode, and one light enough for any dark gray in
 * dark mode. A translucent fill is none: it leaves the ground as it was.
 */
const OWN_FILL: Record<Theme, RegExp> = {
  light: /^bg-(?:black|(?:gray|zinc)-(?:800|900|950))$/,
  dark: /^dark:bg-(?:white|crimson-light|(?!opacity-)[a-z]+-(?:50|100|200|300|400))$/,
};

/**
 * Decoration, which AA does not cover (WCAG 1.4.3): marks hidden from
 * assistive technology that add nothing to the text beside them. Each is
 * named by its file and its whole class list, so that a change to either ends
 * its exemption.
 */
const DECORATIVE = [
  {
    path: 'components/features/agents/sidebar/ArchivedTasksView.tsx',
    classes: 'mx-auto mb-4 h-7 w-7 text-gray-300 dark:text-gray-600',
    mark: "the empty archive's icon, above the heading that says so",
  },
];

/** A quoted string on one line, or a template literal with its `${...}` holes. */
const LITERAL = /'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`/g;
/** A literal or a comment, whichever starts first, so neither hides inside the other. */
const LITERAL_OR_COMMENT = new RegExp(`${LITERAL.source}|//[^\\n]*|/\\*[\\s\\S]*?\\*/`, 'g');
/** The start of an expression that composes one class list from its pieces. */
const OPENER = /\bclassName=\{|\b(?:cn|clsx)\(/g;

/** Every character but a line break as a space, so offsets and line numbers stay. */
const blank = (text: string) => text.replace(/[^\n]/g, ' ');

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
 * The line of each class expression in `source` whose classes `match`. A class
 * expression is a quoted string, a template literal (with the strings in its
 * holes), or a whole `className={...}` expression or `cn(...)` or `clsx(...)`
 * call; comments are none. Classes are the words between spaces and quotes,
 * so `hover:text-gray-400` is not `text-gray-400`.
 */
function classLines(source: string, match: (classes: string[]) => boolean): number[] {
  const code = source.replace(LITERAL_OR_COMMENT, (found) =>
    found.startsWith('/') ? blank(found) : found,
  );
  const bare = code.replace(LITERAL, blank);
  const spans = [...code.matchAll(LITERAL)].map((found) => [
    found.index,
    found.index + found[0].length,
  ]);
  for (const found of bare.matchAll(OPENER)) {
    spans.push([found.index, closing(bare, found.index + found[0].length - 1)]);
  }
  const lines = new Set<number>();
  for (const [start, end] of spans) {
    const classes = code
      .slice(start, end)
      .split(/[\s'"`]+/)
      .filter(Boolean);
    if (match(classes)) lines.add(code.slice(0, start).split('\n').length);
  }
  return [...lines].sort((a, b) => a - b);
}

/**
 * The line of each class expression in `source` that sets both classes of the
 * pair. Its `text-gray-400` alone is under AA on white, which `lightLines`
 * finds, so only the scanner's tests use this, as a match that needs two
 * classes in one list.
 */
const pairedLines = (source: string) =>
  classLines(source, (classes) => PAIR.every((name) => classes.includes(name)));

/** The neutral a class sets text or a placeholder in, the theme it shows in, and its opacity. */
interface Ink {
  theme: Theme;
  color: Rgb;
  opacity: number;
}

/**
 * The ink `name` sets, read as Tailwind reads the class: its variants, split
 * at colons outside brackets, then its utility. `placeholder:`, a breakpoint
 * and a media query leave the theme as it is, and `dark:` alone picks dark
 * mode; any other variant is a state, which this does not read.
 */
function inkOf(name: string): Ink | null {
  const parts = name.match(/(?:\[[^\]]*\]|[^:])+/g) ?? [];
  const utility = (parts.pop() ?? '').replace(/^!/, '');
  const variants = parts.filter((part) => part !== 'placeholder' && !SCREEN.test(part)).join(':');
  const theme = variants === '' ? 'light' : variants === 'dark' ? 'dark' : null;
  const [, palette, step, percent, fraction, unit] = NEUTRAL_INK.exec(utility) ?? [];
  const value = palette === undefined ? undefined : NEUTRAL[palette][step];
  if (theme === null || value === undefined) return null;
  // `/60` and `/[60%]` are percentages, `/[0.6]` a fraction; as in CSS, past 1 is 1.
  const opacity = percent ? Number(percent) / 100 : Number(fraction ?? 1) / (unit ? 100 : 1);
  return { theme, color: hex(value), opacity: Math.min(opacity, 1) };
}

/**
 * Whether `classes` set text or a placeholder in a gray under AA on `theme`'s
 * surface, unless they paint their own fill against that theme.
 */
function underAA(classes: string[], theme: Theme): boolean {
  if (classes.some((name) => OWN_FILL[theme].test(name))) return false;
  const ground = SURFACE[theme];
  return classes.some((name) => {
    const ink = inkOf(name);
    return ink?.theme === theme && contrast(over(ink.color, ink.opacity, ground), ground) < AA;
  });
}

const inLight = (classes: string[]) => underAA(classes, 'light');
const inDark = (classes: string[]) => underAA(classes, 'dark');

/** The line of each class expression in `source` with light-mode gray ink under AA. */
const lightLines = (source: string) => classLines(source, inLight);
/** The line of each class expression in `source` with dark-mode gray ink under AA. */
const darkLines = (source: string) => classLines(source, inDark);

/** The line of each `@apply` in the stylesheet `css` whose classes `match`; comments are none. */
function appliedLines(css: string, match: (classes: string[]) => boolean): number[] {
  const code = css.replace(/\/\*[\s\S]*?\*\//g, blank);
  const lines = [...code.matchAll(/@apply\s([^;}]*)/g)]
    .filter((found) => match(found[1].split(/\s+/).filter(Boolean)))
    .map((found) => code.slice(0, found.index).split('\n').length);
  return [...new Set(lines)];
}

/** The source files in `dir` that can set a class: code and stylesheets, but not tests. */
function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(?:tsx?|css)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

/** Whether `classes`, in the file at `path` in `src`, are a mark `DECORATIVE` names. */
const isDecorative = (path: string, classes: string[]) =>
  DECORATIVE.some((mark) => mark.path === path && mark.classes === classes.join(' '));

/**
 * Where in `src` a class list that `match`es is, as `path:line`, but for those
 * `exempt` names: by default, decoration.
 */
function offenders(
  match: (classes: string[]) => boolean,
  exempt: (path: string, classes: string[]) => boolean = isDecorative,
): string[] {
  return sources(SRC).flatMap((path) => {
    const name = relative(SRC, path);
    const found = (classes: string[]) => match(classes) && !exempt(name, classes);
    const source = readFileSync(path, 'utf8');
    const lines = path.endsWith('.css') ? appliedLines(source, found) : classLines(source, found);
    return lines.map((line) => `${name}:${line}`);
  });
}

/** A class's utility once its variants and `!` are gone, split as Tailwind splits it. */
function utilityOf(name: string): string {
  const parts = name.match(/(?:\[[^\]]*\]|[^:])+/g) ?? [];
  return (parts.pop() ?? '').replace(/^!/, '');
}

/** The muted ink at an opacity, as a color or a placeholder color, in any variant. */
const FADED_MUTED = /^(?:placeholder-|text-)muted\/(?:\d+|\[[^\]]+\])$/;

/** Whether `classes` fade the muted ink. */
const fadesMuted = (classes: string[]) => classes.some((name) => FADED_MUTED.test(utilityOf(name)));

/** The grounds the muted and secondary inks are set on in `theme`, by name. */
function mutedGrounds(theme: Theme): Record<string, Rgb> {
  const grounds: Record<string, Rgb> = {};
  for (const name of ['surface', 'surface-raised', 'surface-muted', 'surface-hover']) {
    grounds[name] = themeColor(theme, name);
  }
  // The composer's footer: 60% of the muted surface over the composer's own.
  grounds['surface-muted/60'] = over(grounds['surface-muted'], 0.6, grounds.surface);
  return grounds;
}

/** Text smaller than this is too small to read as secondary text. */
const LEAST_TEXT_PX = 12;

/**
 * The size in px a class sets text in, if it sets one in px or rem, with or
 * without a line height after `/`; `em` is relative.
 */
function textPx(name: string): number | null {
  const [, value, unit] =
    /^text-\[(\d*\.?\d+)(px|rem)\](?:\/(?:\d+|\[[^\]]+\]))?$/.exec(utilityOf(name)) ?? [];
  if (value === undefined) return null;
  return Number(value) * (unit === 'rem' ? 16 : 1);
}

/** Whether `classes` set text under the least size, in any variant. */
const underLeastSize = (classes: string[]) =>
  classes.some((name) => (textPx(name) ?? LEAST_TEXT_PX) < LEAST_TEXT_PX);

/**
 * The text that may stay under 12px: a glyph or a key in a box sized for it,
 * each named by its file and the classes that place it. The review mark, the
 * chevrons and the Esc key read at AA on their fills in both
 * themes. The to-do check (3.8:1 on white) and the count's dot are graphics
 * for a state, which need 3:1, and the dot takes its count's color.
 */
const SMALL = [
  {
    path: 'components/features/agents/sidebar/SidebarRows.tsx',
    classes: 'h-3.5 w-3.5 rounded-full text-[10px] font-bold text-status-warning',
    mark: "a sidebar row's review mark, a ! in a 14px circle, hidden from assistive technology",
  },
  {
    path: 'components/features/agents/conversation/ToolActivityDetails.tsx',
    classes: 'h-4 w-4 shrink-0 rounded-full border text-[10px]',
    mark: "a to-do item's status, a check or a dot in a 16px circle, hidden from assistive technology",
  },
  {
    path: 'components/features/agents/context/FileActivityRows.tsx',
    classes: 'w-3 shrink-0 text-[10px] text-muted transition-transform',
    mark: "a file row's disclosure chevron, hidden from assistive technology",
  },
  {
    path: 'components/features/agents/context/FileActivityRows.tsx',
    classes: 'text-[7px]',
    mark: "the colored dot beside a file's operation count, whose words only a screen reader gets",
  },
  {
    path: 'components/features/agents/job-detail/HeaderControls.tsx',
    classes: 'rounded bg-surface-muted px-1 text-[10px] text-muted',
    mark: "the Stop button's Esc key, hidden from assistive technology",
  },
  {
    path: 'app/(agents)/admin/measurements/SamplesPanel.tsx',
    classes: 'text-[10px] text-muted transition-transform',
    mark: "a measurement row's disclosure triangle, hidden from assistive technology",
  },
];

/**
 * The home page's picture of the product: the app drawn at a reduced scale,
 * hidden from assistive technology. Its stylesheet is named whole. The page's
 * sections (`LandingSections.tsx`) draw no picture, so `classes` names nothing
 * there and all their text is held to 12px.
 */
const PICTURE_STYLES = ['components/features/landing/ProductDemo.module.css'];
const PICTURE_TEXT: { path: string; classes: string[] } = {
  path: 'components/features/landing/LandingSections.tsx',
  classes: [],
};

/** Whether `classes`, in the file at `path` in `src`, are text `SMALL` or a picture allows. */
const smallAllowed = (path: string, classes: string[]) =>
  PICTURE_STYLES.includes(path) ||
  (path === PICTURE_TEXT.path && PICTURE_TEXT.classes.includes(classes.join(' '))) ||
  SMALL.some(
    (small) =>
      small.path === path && small.classes.split(' ').every((name) => classes.includes(name)),
  );

/** The line of each `font-size` under the least size in the stylesheet `css`, in px or rem. */
function smallFontSizeLines(css: string): number[] {
  const lines: number[] = [];
  postcss.parse(css).walkDecls('font-size', (declaration) => {
    const [, value, unit] = /^(\d*\.?\d+)(px|rem)$/.exec(declaration.value.trim()) ?? [];
    if (value === undefined) return;
    const px = Number(value) * (unit === 'rem' ? 16 : 1);
    if (px < LEAST_TEXT_PX) lines.push(declaration.source?.start?.line ?? 0);
  });
  return lines;
}

describe('muted text contrast', () => {
  it('sets no text or placeholder in a gray under AA on white, whatever its dark half', () => {
    expect(offenders(inLight)).toEqual([]);
  });

  it('sets no dark-mode text or placeholder in a gray under AA on the dark surface', () => {
    expect(offenders(inDark)).toEqual([]);
  });

  it('finds a base text-gray-400 whatever its dark half, or with none', () => {
    // The turn footer's dash as it was, which the pair does not match.
    const dash = '<span className="text-gray-400 dark:text-gray-600">—</span>';
    expect(pairedLines(dash)).toEqual([]);
    expect(lightLines(dash)).toEqual([1]);
    expect(lightLines("const base = 'text-gray-400';")).toEqual([1]);
    // Its variants are other classes, and a comment sets none.
    expect(
      lightLines("'hover:text-gray-400 dark:text-gray-400 group-hover:text-gray-400'"),
    ).toEqual([]);
    expect(lightLines("// It was 'text-gray-400'; use `text-muted`.")).toEqual([]);
  });

  it('finds a placeholder in text-gray-400, not one in text-muted', () => {
    // The workspace path field as it was.
    const field =
      '<input className="text-gray-800 placeholder:text-gray-400 dark:placeholder:text-gray-500" />';
    expect(lightLines(field)).toEqual([1]);
    expect(lightLines("'placeholder:text-muted'")).toEqual([]);
    // Dark mode's own placeholder is a variant, and reads at AA there.
    expect(lightLines("'dark:placeholder:text-gray-400'")).toEqual([]);
  });

  it('finds every gray lighter than 500, for text or a placeholder', () => {
    // The workspace preview's line numbers as they were: 1.5:1 on white.
    const lineNumber =
      '<span className="pr-4 text-right text-gray-300 dark:text-gray-600">1</span>';
    expect(lightLines(lineNumber)).toEqual([1]);
    for (const step of ['50', '100', '200', '300', '400']) {
      expect(lightLines(`'text-gray-${step}'`), step).toEqual([1]);
      expect(lightLines(`'placeholder:text-gray-${step}'`), step).toEqual([1]);
    }
    // From 500 on, a gray reads at AA on white: 4.8:1, and more as it darkens.
    for (const step of ['500', '600', '700', '800', '900', '950']) {
      expect(lightLines(`'text-gray-${step} placeholder:text-gray-${step}'`), step).toEqual([]);
    }
  });

  it('leaves light ink to a dark fill of its own, not to a translucent or hovered one', () => {
    // A tool call's output: light on gray-950 in both themes.
    expect(lightLines("'bg-gray-950 p-3 font-mono text-xs text-gray-200'")).toEqual([]);
    // A backdrop's quarter of gray-900 leaves the ground light.
    expect(lightLines("'bg-gray-900/25 text-gray-300'")).toEqual([1]);
    expect(lightLines("'hover:bg-gray-900 text-gray-300'")).toEqual([1]);
  });

  it('finds a dark half under AA on the dark surface, beside the muted token or not', () => {
    // The turn footer's dash with its old dark half back: 2.3:1.
    expect(darkLines("'text-muted dark:text-gray-600'")).toEqual([1]);
    // An older field's dark placeholder, which outranks the token there: 3.7:1.
    expect(darkLines("'placeholder:text-muted dark:placeholder:text-gray-500'")).toEqual([1]);
    for (const step of ['500', '600', '700', '800', '900', '950']) {
      expect(darkLines(`'dark:text-gray-${step}'`), step).toEqual([1]);
      expect(darkLines(`'dark:placeholder:text-gray-${step}'`), step).toEqual([1]);
    }
    // Up to 400, a gray reads at AA there: 6.9:1, and more as it lightens.
    for (const step of ['50', '100', '200', '300', '400']) {
      const half = `'dark:text-gray-${step} dark:placeholder:text-gray-${step}'`;
      expect(darkLines(half), step).toEqual([]);
    }
    // Light mode's classes, and dark mode's other states, are not its halves.
    expect(darkLines("'text-gray-600 dark:hover:text-gray-600'")).toEqual([]);
  });

  it('leaves dark ink to a light fill of its own in dark mode, not to a translucent one', () => {
    // The inverted button: gray-900 on gray-100 in dark mode.
    const button = "'bg-gray-900 text-white dark:bg-gray-100 dark:text-gray-900'";
    expect(darkLines(button)).toEqual([]);
    expect(darkLines("'dark:bg-crimson-light dark:text-gray-950'")).toEqual([]);
    // A hover's 5% of white leaves the ground dark, and so, at rest, does a
    // fill that only the pointer brings.
    expect(darkLines("'dark:bg-white/5 dark:text-gray-600'")).toEqual([1]);
    expect(darkLines("'dark:hover:bg-white dark:text-gray-600'")).toEqual([1]);
  });

  it('finds a gray however the class spells it', () => {
    const light = [
      '!text-gray-400',
      'md:!text-gray-400',
      'max-md:text-gray-400',
      'min-[1101px]:text-gray-400',
      '[@media(pointer:coarse)]:text-gray-400',
      'text-zinc-400',
      'placeholder:text-zinc-300',
      'placeholder-gray-400',
      'sm:placeholder-zinc-400',
    ];
    for (const name of light) expect(lightLines(`'${name}'`), name).toEqual([1]);
    const dark = [
      'dark:!text-gray-600',
      'dark:md:text-gray-600',
      'md:dark:text-gray-600',
      'dark:text-zinc-500',
      'dark:placeholder:text-zinc-600',
      'dark:placeholder-gray-500',
    ];
    for (const name of dark) expect(darkLines(`'${name}'`), name).toEqual([1]);
    // The turn's attempt footer, in zinc: 4.8:1 on white and 6.9:1 on the dark surface.
    expect(lightLines("'text-xs text-zinc-500 dark:text-zinc-400'")).toEqual([]);
    expect(darkLines("'text-xs text-zinc-500 dark:text-zinc-400'")).toEqual([]);
    // A state is still not the class at rest, however it is spelled.
    expect(lightLines("'md:hover:!text-gray-400 group-hover:text-zinc-400'")).toEqual([]);
  });

  it('fades a gray onto the ground by its opacity', () => {
    // A step that reads alone can fail faded: 500 at 90% is 4.0:1 on white.
    for (const name of [
      'text-gray-400/60',
      'text-gray-500/90',
      'text-gray-600/[0.5]',
      'placeholder:text-gray-700/[40%]',
    ]) {
      expect(lightLines(`'${name}'`), name).toEqual([1]);
    }
    expect(lightLines("'text-gray-600/90 text-gray-700/[0.8]'")).toEqual([]);
    expect(darkLines("'dark:text-gray-400/60'")).toEqual([1]);
    expect(darkLines("'dark:text-gray-400/90 dark:text-gray-300/60'")).toEqual([]);
  });

  it("reads a stylesheet's @apply as a class list, and its comments as none", () => {
    const css = [
      '.hint {',
      '  @apply text-xs text-gray-400;',
      '}',
      '/* It was @apply text-gray-400; */',
      '.dash { @apply text-muted dark:text-gray-600 !important; }',
    ].join('\n');
    expect(appliedLines(css, inLight)).toEqual([2]);
    expect(appliedLines(css, inDark)).toEqual([5]);
  });

  it('exempts only the decorative marks it names, each still in place and under AA', () => {
    for (const { path, classes, mark } of DECORATIVE) {
      const source = readFileSync(join(SRC, path), 'utf8');
      expect(
        classLines(source, (found) => found.join(' ') === classes),
        mark,
      ).toHaveLength(1);
      expect(lightLines(`'${classes}'`), mark).toEqual([1]);
    }
  });

  it('gives a placeholder with no class the muted ink, at AA on every field ground', async () => {
    const root = await compiledGlobals();
    for (const field of ['input', 'textarea']) {
      // Every rule for the bare element's placeholder ties on specificity, so
      // the last color one sets is the one a field shows: preflight's comes first.
      const inks: string[] = [];
      root.walkRules((rule) => {
        if (!rule.selectors.includes(`${field}::placeholder`)) return;
        rule.walkDecls('color', (declaration) => {
          inks.push(declaration.value);
        });
      });
      expect(inks.at(-1), field).toBe('rgb(var(--ui-muted))');
    }
    for (const theme of ['light', 'dark'] as const) {
      const muted = themeColor(theme, 'muted');
      for (const ground of fieldGrounds(theme)) {
        expect(contrast(muted, ground), `${theme}, on ${ground}`).toBeGreaterThanOrEqual(AA);
      }
    }
  });

  it('reads the muted ink at AA on every surface it is set on, in both themes', () => {
    for (const theme of ['light', 'dark'] as const) {
      const muted = themeColor(theme, 'muted');
      for (const [name, ground] of Object.entries(mutedGrounds(theme))) {
        expect(contrast(muted, ground), `${theme}, on ${name}`).toBeGreaterThanOrEqual(AA);
      }
    }
  });

  it('reads the secondary ink at AA on every surface, between the foreground and the muted ink', () => {
    for (const theme of ['light', 'dark'] as const) {
      const [foreground, secondary, muted] = ['foreground', 'ink-secondary', 'muted'].map((name) =>
        themeColor(theme, name),
      );
      for (const [name, ground] of Object.entries(mutedGrounds(theme))) {
        const on = `${theme}, on ${name}`;
        expect(contrast(secondary, ground), on).toBeGreaterThanOrEqual(AA);
        expect(contrast(secondary, ground), on).toBeLessThan(contrast(foreground, ground));
        expect(contrast(secondary, ground), on).toBeGreaterThan(contrast(muted, ground));
      }
    }
  });

  it("sets each theme's secondary ink the same step from its foreground", () => {
    // How far the secondary ink is from the foreground towards the muted ink,
    // in contrast on the surface, on a log scale: 0.436 in the light theme,
    // where the ink is zinc-700. The dark theme's gray, #CCCCD2, is within
    // 0.01 of it: a step of one in the gray's channels moves it by 0.012.
    const step = (theme: Theme) => {
      const [foreground, secondary, muted] = ['foreground', 'ink-secondary', 'muted'].map((name) =>
        contrast(themeColor(theme, name), SURFACE[theme]),
      );
      return Math.log(foreground / secondary) / Math.log(foreground / muted);
    };
    expect(step('light')).toBeCloseTo(0.436, 3);
    expect(Math.abs(step('dark') - step('light'))).toBeLessThan(0.01);
  });

  it('sets the muted ink at full strength, since any opacity takes it under AA', () => {
    expect(offenders(fadesMuted)).toEqual([]);
    // The sidebar's timestamps as they were: 3.4:1 on the sidebar.
    const light = themeColor('light', 'muted');
    const sidebar = themeColor('light', 'surface-muted');
    expect(contrast(over(light, 0.8, sidebar), sidebar)).toBeLessThan(AA);
    // So is the least fade on the light hover ground.
    const hover = themeColor('light', 'surface-hover');
    expect(contrast(over(light, 0.95, hover), hover)).toBeLessThan(AA);
  });

  it('finds the muted ink faded however the class spells it', () => {
    for (const name of [
      'text-muted/80',
      'text-muted/[0.8]',
      '!text-muted/70',
      'dark:text-muted/90',
      'md:text-muted/[85%]',
      'placeholder:text-muted/60',
      'placeholder-muted/60',
    ]) {
      expect(classLines(`'${name}'`, fadesMuted), name).toEqual([1]);
    }
    // At full strength, or as a border or a fill, it is no faded ink.
    expect(classLines("'text-muted border-muted/60 bg-muted/10'", fadesMuted)).toEqual([]);
    expect(classLines("'hover:text-muted placeholder:text-muted'", fadesMuted)).toEqual([]);
  });

  it('finds the pair in one class list spread over lines', () => {
    const call = [
      'const muted = cn(',
      "  'text-gray-400',",
      "  active && 'font-medium',",
      "  'dark:text-gray-500',",
      ');',
    ];
    expect(pairedLines(call.join('\n'))).toEqual([1]);
    const element = [
      '<span',
      '  className={`text-xs ${',
      "    active ? 'text-gray-400' : ''",
      '  } dark:text-gray-500`}',
      '/>',
    ];
    expect(pairedLines(element.join('\n'))).toEqual([2]);
    expect(pairedLines("<b className='text-gray-400 dark:text-gray-500' />")).toEqual([1]);
  });

  it('keeps two class lists on one line apart', () => {
    // A bracket inside a string is no bracket of the call around it.
    const elements =
      '<i className={cn(char === "(" && "font-mono", "text-gray-400")} /><b className={cn("dark:text-gray-500")} />';
    expect(pairedLines(elements)).toEqual([]);
    expect(pairedLines("const base = 'text-gray-400'; const dark = 'dark:text-gray-500';")).toEqual(
      [],
    );
  });

  it('reads whole classes in code only, not variants, comments or prose', () => {
    expect(pairedLines("'hover:text-gray-400 dark:text-gray-500'")).toEqual([]);
    expect(pairedLines("'text-gray-400 dark:hover:text-gray-500'")).toEqual([]);
    // Quoted in a comment, the pair is no class list, and a lone backtick there
    // opens no template literal that would swallow the lines after it.
    const commented = [
      "// It was 'text-gray-400 dark:text-gray-500'; use `text-muted.",
      "const base = 'text-gray-400';",
      "const dark = 'dark:text-gray-500';",
      'const label = `${base}`;',
    ];
    expect(pairedLines(commented.join('\n'))).toEqual([]);
    // Nor does a string that names cn( open a call that runs to the end of the file.
    const quoted = [
      "const hint = 'Join the classes with cn(';",
      "const base = 'text-gray-400';",
      "const dark = 'dark:text-gray-500';",
    ];
    expect(pairedLines(quoted.join('\n'))).toEqual([]);
  });
});

describe('secondary text size', () => {
  it('sets no text under 12px but the glyphs and pictures it names', () => {
    expect(offenders(underLeastSize, smallAllowed)).toEqual([]);
  });

  it('sets no font-size under 12px in a stylesheet but the pictures it names', () => {
    const found = sources(SRC)
      .filter((path) => path.endsWith('.css') && !PICTURE_STYLES.includes(relative(SRC, path)))
      .flatMap((path) =>
        smallFontSizeLines(readFileSync(path, 'utf8')).map(
          (line) => `${relative(SRC, path)}:${line}`,
        ),
      );
    expect(found).toEqual([]);
  });

  it('reads a size in px or rem in any variant, and leaves em and named sizes alone', () => {
    for (const name of [
      'text-[11px]',
      'text-[10.5px]',
      '!text-[11px]',
      'md:text-[10px]',
      'group-hover:text-[11px]',
      'text-[0.6875rem]',
      'text-[11px]/4',
      'text-[11px]/[14px]',
    ]) {
      expect(classLines(`'${name}'`, underLeastSize), name).toEqual([1]);
    }
    for (const name of [
      'text-[12px]',
      'text-xs',
      'text-[0.75rem]',
      'text-[0.85em]',
      'text-[13px]',
      'text-[12px]/4',
    ]) {
      expect(classLines(`'${name}'`, underLeastSize), name).toEqual([]);
    }
    expect(appliedLines('.label { @apply text-[11px] uppercase; }', underLeastSize)).toEqual([1]);
    expect(smallFontSizeLines('.a { font-size: 11px; }\n.b { font-size: 0.9em; }')).toEqual([1]);
    expect(smallFontSizeLines('.a { font-size: 12px; }\n.b { font-size: 0.75rem; }')).toEqual([]);
  });

  it('allows only the glyphs it names, each still in place and under 12px', () => {
    for (const { path, classes, mark } of SMALL) {
      const source = readFileSync(join(SRC, path), 'utf8');
      const named = classes.split(' ');
      const lines = classLines(source, (found) => named.every((name) => found.includes(name)));
      expect(lines, mark).toHaveLength(1);
      expect(underLeastSize(named), mark).toBe(true);
    }
    for (const path of PICTURE_STYLES) expect(statSync(join(SRC, path)).isFile(), path).toBe(true);
    const pictures = readFileSync(join(SRC, PICTURE_TEXT.path), 'utf8');
    for (const classes of PICTURE_TEXT.classes) {
      const lines = classLines(pictures, (found) => found.join(' ') === classes);
      expect(lines, classes).toHaveLength(1);
      expect(underLeastSize(classes.split(' ')), classes).toBe(true);
    }
  });
});

/**
 * A live run's state pulses in its status colour: the sidebar row's icon and
 * the header pill's dot (`ui-pulse` in globals.css). At its faintest the blue
 * still has to read as a graphic, 3:1, on every ground it sits on. Tailwind's
 * `animate-pulse` faded it to half, 2.3:1 on the light sidebar.
 */
describe('a live state’s pulse', () => {
  /** WCAG's least contrast for a graphic that carries meaning (1.4.11). */
  const GRAPHIC = 3;
  /** The sidebar, a hovered row, the open row and the page. */
  const GROUNDS = ['surface-muted', 'surface-hover', 'surface-raised', 'surface'];

  function pulseDim(): number {
    const values: string[] = [];
    STYLESHEET.walkRules(':root', (rule) => {
      rule.walkDecls('--ui-pulse-dim', (declaration) => {
        values.push(declaration.value);
      });
    });
    return Number(values.at(-1));
  }

  it('fades only as far as --ui-pulse-dim', () => {
    const steps: string[] = [];
    STYLESHEET.walkAtRules('keyframes', (rule) => {
      if (rule.params === 'ui-pulse')
        rule.walkDecls('opacity', (step) => void steps.push(step.value));
    });
    expect(steps).toEqual(['var(--ui-pulse-dim)']);
  });

  it.each(['light', 'dark'] as const)(
    'keeps the %s theme’s blue at 3:1 at its faintest',
    (theme) => {
      const blue = themeColor(theme, 'status-info');
      for (const name of GROUNDS) {
        const ground = themeColor(theme, name);
        expect(contrast(over(blue, pulseDim(), ground), ground), name).toBeGreaterThanOrEqual(
          GRAPHIC,
        );
      }
    },
  );

  it('would not at half, as animate-pulse had it', () => {
    const sidebar = themeColor('light', 'surface-muted');
    const blue = themeColor('light', 'status-info');
    expect(contrast(over(blue, 0.5, sidebar), sidebar)).toBeLessThan(GRAPHIC);
  });
});
