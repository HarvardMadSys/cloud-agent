import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/**
 * A text field takes its look from `ui-input` (globals.css), and its label, hint and error from
 * `FormField`, so every form looks and behaves the same.
 */

const SOURCE = join(__dirname, '..');

/** Fields that are not drawn as a box of their own, by a part of their classes. */
const NOT_INPUTS: Record<string, string[]> = {
  // Edited in place in the queue's own row, in its small type.
  'components/features/agents/composer/PendingMessageQueue.tsx': ['resize-none rounded-md border'],
};

/** Labels that are not over a field of a form, by a part of what they say. */
const NOT_FIELDS: Record<string, string[]> = {
  // Names a search field.
  'components/features/agents/mcp/McpCatalogBrowser.tsx': ['mcpAdd.directory.search'],
  // A file's name, in the bar over its editor.
  'components/features/agents/mcp/McpImportStep.tsx': ['mcp.json'],
  // Names a setting beside its control, which is a switch or a button as often as a field.
  'components/features/admin/values/SettingRow.tsx': ['{field.label}'],
};

/** Not a text field, or a search field, which has a look of its own. */
const OTHER_TYPES = /type="(?:checkbox|radio|range|color|file|search)"/;
/** A border class, but for those that take one away. */
const BOX = /(?<![\w:-])border(?![\w-]*-(?:0|none|hidden|transparent)(?![\w-]))(?![\w])/;
/** A tick, a switch or a slider: its label sits beside it, in its own type. */
const TICK_TYPE = /type=(?:"(?:checkbox|radio|range|color|search)"|\{)/;
const LABEL_TYPE = /(?<![\w:-])(?:font-medium|text-secondary|text-gray-\d+)(?![\w-])/;

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return entry.name.endsWith('.tsx') && !entry.name.includes('.test.') ? [path] : [];
  });
}

/** Each opening tag of the given names, whole, with braces matched. */
function openingTags(source: string, names: string): { at: number; tag: string }[] {
  return [...source.matchAll(new RegExp(`<(?:${names})(?=[\\s<>])`, 'g'))].map((match) => {
    let depth = 0;
    let end = match.index;
    for (; end < source.length; end += 1) {
      if (source[end] === '{') depth += 1;
      else if (source[end] === '}') depth -= 1;
      else if (source[end] === '>' && depth === 0) break;
    }
    return { at: match.index, tag: source.slice(match.index, end + 1) };
  });
}

/** A tag's classes, with the constants of the same file that they name written out. */
function classesOf(tag: string, source: string): string {
  const written = /className=(\{[\s\S]*?\}(?=\s|\/?>)|"[^"]*")/.exec(tag)?.[1] ?? '';
  const names = written.startsWith('"') ? [] : (written.match(/\b[A-Za-z_]\w*\b/g) ?? []);
  const constants = names.map(
    (name) => new RegExp(`const ${name} =\\s*(['"\`])([\\s\\S]*?)\\1;`).exec(source)?.[2] ?? '',
  );
  return [written, ...constants].join(' ');
}

/** A size for text that holds on a phone, where Safari zooms on a field under 16px. */
const SMALL_TYPE =
  /(?<![\w:-])(?:(?!(?:md|lg|xl|2xl):)[^\s"'`:]+:)*text-(?:xs|sm|\[(?:\d|1[0-5])(?:\.\d+)?px\])/;
const PHONE_TYPE = 'max-md:[@media(pointer:coarse)]:text-base';

const lineAt = (source: string, at: number) => source.slice(0, at).split('\n').length;

/** The lines of text fields and selects with a border of their own in place of `ui-input`. */
function handMadeInputs(source: string, allowed: string[] = []): number[] {
  return openingTags(source, 'input|textarea|Select|PasswordInput|SuggestionInput').flatMap(
    ({ at, tag }) => {
      const classes = classesOf(tag, source);
      const byHand = !OTHER_TYPES.test(tag) && BOX.test(classes) && !classes.includes('ui-input');
      return byHand && !allowed.some((part) => classes.includes(part)) ? [lineAt(source, at)] : [];
    },
  );
}

/** The lines of fields to type in whose own text size keeps the phone's 16px from them. */
function smallOnPhones(source: string): number[] {
  return openingTags(source, 'input|textarea|PasswordInput|SuggestionInput').flatMap(
    ({ at, tag }) => {
      const classes = classesOf(tag, source);
      const typedIn = !OTHER_TYPES.test(tag) && !/\sreadOnly(?=[\s/>])/.test(tag);
      const small = SMALL_TYPE.test(classes) && !classes.includes(PHONE_TYPE);
      return typedIn && small ? [lineAt(source, at)] : [];
    },
  );
}

/** The control that a label holds or names is not a text field. */
function labelsOther(tag: string, inside: string, source: string): boolean {
  const target = /htmlFor=("[^"]*"|\{[^}]*\})/.exec(tag)?.[1];
  const controls = [
    ...openingTags(inside, 'input|Switch'),
    ...openingTags(source, 'input|Switch|button').filter((one) =>
      target ? one.tag.split(/\s+(?=id=)/).some((part) => part.startsWith(`id=${target}`)) : false,
    ),
  ];
  return controls.some(({ tag: one }) => /^<(?:Switch|button)/.test(one) || TICK_TYPE.test(one));
}

/** The lines of labels that set their own type over a text field. */
function handMadeLabels(source: string, allowed: string[] = []): number[] {
  return openingTags(source, 'label').flatMap(({ at, tag }) => {
    const inside = source.slice(at, source.indexOf('</label>', at));
    const byHand = !labelsOther(tag, inside, source) && LABEL_TYPE.test(classesOf(tag, source));
    return byHand && !allowed.some((part) => inside.includes(part)) ? [lineAt(source, at)] : [];
  });
}

function found(
  check: (source: string, allowed?: string[]) => number[],
  allowed: typeof NOT_INPUTS,
) {
  const files = sources(SOURCE);
  expect(files.length).toBeGreaterThan(100);
  return files.flatMap((path) => {
    const name = relative(SOURCE, path);
    return check(readFileSync(path, 'utf8'), allowed[name]).map((line) => `${name}:${line}`);
  });
}

describe('text fields', () => {
  it('use the shared input class', () => {
    expect(found(handMadeInputs, NOT_INPUTS)).toEqual([]);
  });

  it('take their label from FormField', () => {
    expect(found(handMadeLabels, NOT_FIELDS)).toEqual([]);
  });

  it('leave their text at 16px on a phone', () => {
    expect(found(smallOnPhones, {})).toEqual([]);
  });

  it('keep the error colour on their border while focused', () => {
    const rules = readFileSync(join(__dirname, 'globals.css'), 'utf8');
    const focus = rules.indexOf('\n  .ui-input:focus-visible {');
    expect(focus).toBeGreaterThan(0);
    // The two selectors weigh the same, so the later one wins.
    expect(rules.indexOf("\n  .ui-input[aria-invalid='true'] {")).toBeGreaterThan(focus);
  });

  it('finds a field that makes a phone zoom', () => {
    const field = (classes: string) => smallOnPhones(`<input\n  className="${classes}"\n/>`);
    for (const small of ['text-xs', 'text-[13px]', 'text-base sm:text-sm', 'focus:text-sm'])
      expect(field(`ui-input ${small}`), small).toEqual([1]);
    for (const fine of ['', 'ui-input-code', 'text-base md:text-sm', `text-xs ${PHONE_TYPE}/5`])
      expect(field(`ui-input ${fine}`), fine).toEqual([]);
    expect(smallOnPhones("const SMALL = 'text-xs';\n<textarea className={SMALL} />")).toEqual([2]);
    expect(smallOnPhones('<input readOnly className="text-xs" />')).toEqual([]);
    expect(smallOnPhones('<input readOnly={busy} className="text-xs" />')).toEqual([1]);
  });

  it('finds a field built by hand', () => {
    expect(handMadeInputs('<input className="w-full rounded-lg border px-3" />')).toEqual([1]);
    expect(
      handMadeInputs("const FIELD =\n  'rounded-lg border';\n<textarea className={FIELD} />"),
    ).toEqual([3]);
    expect(handMadeInputs('<input className="ui-input border-transparent" />')).toEqual([]);
    for (const none of ['border-none', 'border-0', 'border-transparent']) {
      expect(handMadeInputs(`<textarea className="${none} bg-transparent" />`), none).toEqual([]);
    }
    expect(handMadeInputs('<input className="border-none border-b" />')).toEqual([1]);
    expect(handMadeInputs('<input type="checkbox" className="border" />')).toEqual([]);
    expect(handMadeInputs('<input type="range" className="border" />')).toEqual([]);
    expect(handMadeLabels('<label className="text-sm font-medium">Name</label>')).toEqual([1]);
    expect(handMadeLabels('<label className="sr-only">Name</label>')).toEqual([]);
    expect(
      handMadeLabels('<label className="text-secondary"><input type="checkbox" />On</label>'),
    ).toEqual([]);
    const label = (body: string) => `<label className="text-sm font-medium">${body}</label>`;
    expect(handMadeLabels(label('Mail <Switch checked={on} />'))).toEqual([]);
    expect(handMadeLabels(label('Zoom <input type="range" />'))).toEqual([]);
    expect(handMadeLabels(label('Name <input value={name} />'))).toEqual([1]);
    const beside = '<label htmlFor={id} className="font-medium">Zoom</label>';
    expect(handMadeLabels(`${beside}\n<input id={id} type="range" />`)).toEqual([]);
    expect(handMadeLabels(`${beside}\n<input id={id} type="text" />`)).toEqual([1]);
  });
});
