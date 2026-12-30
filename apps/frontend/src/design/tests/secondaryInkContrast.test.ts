import { describe, expect, it } from 'vitest';
import {
  read,
  inksUnderAA,
  LITERAL,
  SCREEN,
  sources,
  splitClass,
  THEMES,
  withoutComments,
} from './colorTestSupport';

/**
 * A class string that sets `text-secondary` or `text-muted` beside a fill of its own reads at AA on
 * that fill. Each string is one branch: two strings chosen between are never set together, and a
 * template literal's own text goes with each string in its holes.
 *
 * The secondary ink carries its own dark value, so no gray dark ink stands beside it.
 */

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

const TOKEN_INK = /^text-((?:secondary|muted)(?:\/.+)?)$/;

const setsFill = (classes: string[]) =>
  classes.some((name) => splitClass(name).utility.startsWith('bg-'));

/** The classes that apply when nothing is hovered or focused; of two fills, the later one. */
function resting(classes: string[]): string[] {
  const kept = new Map<string, string>();
  for (const name of classes.map((each) => each.replace(/^placeholder:/, ''))) {
    const { variants, utility } = splitClass(name);
    const theme = variants.filter((variant) => !SCREEN.test(variant)).join(':');
    const property = utility.startsWith('bg-') ? 'bg' : utility;
    if (theme === '' || theme === 'dark') kept.set(`${theme}:${property}`, name);
  }
  return [...kept.values()];
}

function onOwnFill(classes: string[]) {
  const shown = resting(classes);
  const under = setsFill(shown) ? inksUnderAA(shown, TOKEN_INK) : [];
  return THEMES.filter((theme) => under.some((found) => found.startsWith(theme)));
}

const grayBesideSecondary = (classes: string[]) =>
  classes.includes('text-secondary') &&
  classes.some((name) => /^dark:text-(?:gray|zinc)-\d+$/.test(name));

function offenders(match: (classes: string[]) => boolean): string[] {
  return sources().flatMap((path) => {
    const lines = classBranches(read(path))
      .filter((branch) => match(branch.classes))
      .map((branch) => branch.line);
    return [...new Set(lines)].map((line) => `${path}:${line}`);
  });
}

describe('secondary ink on its own fill', () => {
  it('reads the secondary and muted inks at AA on any fill their class string sets', () => {
    expect(offenders((classes) => onOwnFill(classes).length > 0)).toEqual([]);
    const found = offenders(
      (classes) =>
        setsFill(classes) && classes.some((name) => TOKEN_INK.test(splitClass(name).utility)),
    );
    // An empty pass means a broken walk.
    expect(found.length).toBeGreaterThan(20);
  });

  it('finds a token ink on a fill under AA, in the theme it is under in', () => {
    expect(onOwnFill(words('bg-gray-900 text-secondary'))).toEqual(['light']);
    expect(onOwnFill(words('rounded bg-black px-2 text-muted'))).toEqual(['light']);
    expect(onOwnFill(words('bg-white text-secondary dark:bg-gray-100'))).toEqual(['dark']);
    expect(onOwnFill(words('text-xs text-secondary dark:bg-zinc-200'))).toEqual(['dark']);
    // The light theme's fill applies in the dark theme too.
    expect(onOwnFill(words('bg-gray-50 text-secondary'))).toEqual(['dark']);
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
    expect(lines("// 'bg-gray-900 text-secondary'")).toEqual([]);
  });

  it('sets no gray dark ink beside the secondary ink', () => {
    expect(offenders(grayBesideSecondary)).toEqual([]);
    const lines = (source: string) =>
      classBranches(source)
        .filter((branch) => grayBesideSecondary(branch.classes))
        .map((branch) => branch.line);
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
