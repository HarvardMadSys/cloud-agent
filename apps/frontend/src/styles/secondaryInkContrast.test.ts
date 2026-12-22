import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import colors from 'tailwindcss/colors';
import { describe, expect, it } from 'vitest';
import config from '../../tailwind.config';
import {
  AA,
  contrast,
  hex,
  over,
  type Rgb,
  sources,
  splitClass,
  SRC,
  type Theme,
  themeColor,
  themeColorOrNull,
  THEMES,
  withoutComments,
} from './colorTestSupport';

/**
 * The secondary and muted inks, `text-secondary` and `text-muted`, read at AA
 * on every surface of their theme (mutedTextContrast.test.ts). A class list
 * that sets one of them beside a fill of its own puts the ink on that fill
 * instead: the secondary ink, zinc-700 in the light theme, is 1.7:1 on a
 * gray-900 fill, and in the dark theme, #CCCCD2, 1.5:1 on gray-100. This
 * walks every class string and reads each token ink against the fill the same
 * string sets for the theme, the dark theme's own fill if it sets one, else
 * the light theme's, which applies in both. A translucent fill is blended
 * over the theme's surface. A string with no fill is left to the surface test.
 *
 * Each string is one branch: two strings chosen between, such as
 * `on ? 'bg-gray-900 text-white' : 'text-secondary'`, are never set
 * together. A template literal's own text goes with each string in its holes.
 *
 * The secondary ink carries its own dark value, so a class string that sets
 * it beside a gray dark ink (`text-secondary dark:text-gray-400`) sets that
 * gray in dark mode instead. The rewrite that brought the secondary ink in
 * dropped the gray pair's dark half; this keeps one from coming back.
 */

/** A quoted string on one line, or a template literal with its `${...}` holes. */
const LITERAL = /'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`/g;
/** A quoted string, in a template literal's hole. */
const QUOTED = /'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"/g;

const words = (text: string) => text.split(/[\s'"`]+/).filter(Boolean);

/** A template literal's own text, and the code in each of its holes. */
function splitTemplate(literal: string): { spine: string; holes: string[] } {
  const body = literal.slice(1, -1);
  let spine = '';
  const holes: string[] = [];
  for (let index = 0; index < body.length; index += 1) {
    if (body[index] === '\\') {
      spine += body.slice(index, index + 2);
      index += 1;
    } else if (body.startsWith('${', index)) {
      let depth = 1;
      let end = index + 2;
      while (end < body.length && depth > 0) {
        const char = body[end];
        if (char === "'" || char === '"' || char === '`') {
          const close = body.indexOf(char, end + 1);
          end = close === -1 ? body.length : close + 1;
          continue;
        }
        if (char === '{') depth += 1;
        if (char === '}') depth -= 1;
        end += 1;
      }
      holes.push(body.slice(index + 2, end - 1));
      spine += ' ';
      index = end - 1;
    } else spine += body[index];
  }
  return { spine, holes };
}

/** Each branch of each class string in `source`, with its line. */
function classBranches(source: string): { line: number; classes: string[] }[] {
  const code = withoutComments(source);
  const branches: { line: number; classes: string[] }[] = [];
  for (const found of code.matchAll(LITERAL)) {
    const line = code.slice(0, found.index).split('\n').length;
    if (!found[0].startsWith('`')) {
      branches.push({ line, classes: words(found[0]) });
      continue;
    }
    const { spine, holes } = splitTemplate(found[0]);
    branches.push({ line, classes: words(spine) });
    for (const hole of holes) {
      for (const string of hole.matchAll(QUOTED)) {
        branches.push({ line, classes: [...words(spine), ...words(string[0])] });
      }
    }
  }
  return branches;
}

/** The token inks, by their utility, and the variable each theme sets them with. */
const TOKEN_INK: Record<string, string> = {
  'text-secondary': 'ink-secondary',
  'text-muted': 'muted',
};
/** A breakpoint or a media query: under either, the theme and its ground stay as they are. */
const SCREEN = /^(?:(?:max-)?(?:sm|md|lg|xl|2xl)|(?:min|max)-\[[^\]]+\]|\[@media[^\]]*\])$/;

/** The theme a class applies in when nothing is hovered or focused: both, dark only, or none. */
function themeOf(name: string): 'both' | 'dark' | null {
  const { variants } = splitClass(name);
  const kept = variants.filter((variant) => variant !== 'placeholder' && !SCREEN.test(variant));
  if (kept.length === 0) return 'both';
  return kept.length === 1 && kept[0] === 'dark' ? 'dark' : null;
}

/** The class of `classes` that `pattern` matches and applies in `theme`, the dark one first. */
function pick(classes: string[], theme: Theme, pattern: RegExp): string | null {
  const resting = classes.filter((name) => pattern.test(splitClass(name).utility));
  const dark = resting.filter((name) => themeOf(name) === 'dark');
  const both = resting.filter((name) => themeOf(name) === 'both');
  return (theme === 'dark' ? (dark.at(-1) ?? both.at(-1)) : both.at(-1)) ?? null;
}

/** The colors the config names, `surface-raised` or `crimson-light`, as CSS values. */
const CONFIG_COLORS: Record<string, string> = {};
(function flatten(entries: Record<string, unknown>, prefix: string) {
  for (const [key, value] of Object.entries(entries)) {
    const name = key === 'DEFAULT' ? prefix : prefix ? `${prefix}-${key}` : key;
    if (typeof value === 'string') CONFIG_COLORS[name] = value;
    else if (value && typeof value === 'object') flatten(value as Record<string, unknown>, name);
  }
})(config.theme.extend.colors, '');

/** The color a `bg-` or `text-` color name sets in `theme`, or null for none it can tell. */
function colorOf(name: string, theme: Theme): Rgb | null {
  if (name === 'white') return [255, 255, 255];
  if (name === 'black') return [0, 0, 0];
  const value =
    CONFIG_COLORS[name] ??
    (() => {
      const [, palette, step] = /^([a-z]+)-(\d+)$/.exec(name) ?? [];
      const scale = (colors as unknown as Record<string, Record<string, string> | undefined>)[
        palette ?? ''
      ];
      return step && typeof scale === 'object' ? scale[step] : undefined;
    })();
  if (value === undefined) return null;
  const variable = /var\(--ui-([\w-]+)\)/.exec(value);
  if (variable) return themeColorOrNull(theme, variable[1]);
  return /^#[0-9a-fA-F]{6}$/.test(value) ? hex(value) : null;
}

/** A fill's color in `theme`, a translucent one blended over the theme's surface. */
function fillOf(classes: string[], theme: Theme): Rgb | null {
  const name = pick(classes, theme, /^bg-/);
  if (name === null) return null;
  const [, color, percent, fraction, unit] =
    /^bg-([a-z]+(?:-[a-z0-9]+)*?)(?:\/(\d+)|\/\[(\d*\.?\d+)(%?)\])?$/.exec(
      splitClass(name).utility,
    ) ?? [];
  const rgb = color === undefined ? null : colorOf(color, theme);
  if (rgb === null) return null;
  const opacity = percent ? Number(percent) / 100 : Number(fraction ?? 1) / (unit ? 100 : 1);
  return over(rgb, Math.min(opacity, 1), themeColor(theme, 'surface'));
}

/** Whether `classes` set a token ink under AA on the fill they set, in `theme`. */
function underAAOnOwnFill(classes: string[], theme: Theme): boolean {
  const ink = pick(classes, theme, /^text-/);
  if (ink === null) return false;
  const [, token, opacity] =
    /^(text-(?:secondary|muted))(?:\/(\d+))?$/.exec(splitClass(ink).utility) ?? [];
  const fill = fillOf(classes, theme);
  if (token === undefined || fill === null) return false;
  const color = over(
    themeColor(theme, TOKEN_INK[token]),
    opacity ? Number(opacity) / 100 : 1,
    fill,
  );
  return contrast(color, fill) < AA;
}

const onOwnFill = (classes: string[]) => THEMES.filter((theme) => underAAOnOwnFill(classes, theme));

/** Whether `classes` set the secondary ink beside a gray dark ink that takes its place. */
const grayBesideSecondary = (classes: string[]) =>
  classes.includes('text-secondary') &&
  classes.some((name) => /^dark:text-(?:gray|zinc)-\d+$/.test(name));

/** Where in `src` a class string's branch that `match`es is, as `path:line`. */
function offenders(match: (classes: string[]) => boolean): string[] {
  return sources().flatMap((path) => {
    const lines = classBranches(readFileSync(join(SRC, path), 'utf8'))
      .filter((branch) => match(branch.classes))
      .map((branch) => branch.line);
    return [...new Set(lines)].map((line) => `${path}:${line}`);
  });
}

describe('secondary ink on its own fill', () => {
  it('reads the secondary and muted inks at AA on any fill their class string sets', () => {
    expect(offenders((classes) => onOwnFill(classes).length > 0)).toEqual([]);
    // The walk finds the strings it reads: a token ink beside a fill.
    const read = offenders((classes) =>
      THEMES.some((theme) => {
        const ink = pick(classes, theme, /^text-/);
        return (
          ink !== null &&
          /^text-(?:secondary|muted)/.test(splitClass(ink).utility) &&
          fillOf(classes, theme) !== null
        );
      }),
    );
    // An empty pass means a broken walk. The admin pages, their detail pages
    // included, are drawn without filled frames, so they set few fills of
    // their own: 38 in all.
    expect(read.length).toBeGreaterThan(20);
  });

  it('finds a token ink on a fill under AA, in the theme it is under in', () => {
    expect(onOwnFill(words('bg-gray-900 text-secondary'))).toEqual(['light']);
    expect(onOwnFill(words('rounded bg-black px-2 text-muted'))).toEqual(['light']);
    expect(onOwnFill(words('bg-white text-secondary dark:bg-gray-100'))).toEqual(['dark']);
    expect(onOwnFill(words('text-xs text-secondary dark:bg-zinc-200'))).toEqual(['dark']);
    // The light theme's fill applies in the dark theme too.
    expect(onOwnFill(words('bg-gray-50 text-secondary'))).toEqual(['dark']);
    // On the surfaces and their tints, or with no fill, it reads at AA.
    for (const classes of [
      'bg-surface-muted text-muted',
      'bg-surface-hover text-secondary',
      'bg-gray-900/5 text-secondary',
      'text-secondary',
      'bg-gray-900 text-white hover:text-secondary',
      'bg-gray-900 text-secondary dark:bg-surface dark:text-secondary bg-surface',
    ]) {
      expect(onOwnFill(words(classes)), classes).toEqual([]);
    }
  });

  it('reads each branch of a class string apart', () => {
    const choice = "<b className={`px-2 ${on ? 'bg-gray-900 text-white' : 'text-secondary'}`} />";
    expect(classBranches(choice).map((branch) => branch.classes)).toEqual([
      ['px-2'],
      ['px-2', 'bg-gray-900', 'text-white'],
      ['px-2', 'text-secondary'],
    ]);
    const lines = (source: string) =>
      classBranches(source)
        .filter((branch) => onOwnFill(branch.classes).length > 0)
        .map((branch) => branch.line);
    expect(lines(choice)).toEqual([]);
    expect(lines("const a = on ? 'bg-gray-900' : 'text-secondary';")).toEqual([]);
    expect(lines("const a = `bg-gray-900 ${on ? 'text-secondary' : ''}`;")).toEqual([1]);
    // A comment sets no class.
    expect(lines("// 'bg-gray-900 text-secondary'")).toEqual([]);
  });

  it('sets no gray dark ink beside the secondary ink', () => {
    expect(offenders(grayBesideSecondary)).toEqual([]);
    const lines = (source: string) =>
      classBranches(source)
        .filter((branch) => grayBesideSecondary(branch.classes))
        .map((branch) => branch.line);
    // The run's user cell as the first rewrite left it.
    expect(
      lines('const text = `truncate text-xs text-secondary dark:text-gray-400${mono}`;'),
    ).toEqual([1]);
    expect(lines("const a = 'text-secondary dark:text-zinc-300';")).toEqual([1]);
    expect(lines("const a = on ? 'text-secondary' : 'text-gray-700 dark:text-gray-300';")).toEqual(
      [],
    );
    // A hover's dark ink is another state.
    expect(lines("const a = 'text-secondary dark:hover:text-gray-200';")).toEqual([]);
  });
});
