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
  'components/features/agents/mcp/McpCatalogBrowser.tsx': ['Search MCP servers'],
  // A file's name, in the bar over its editor.
  'components/features/agents/mcp/McpImportStep.tsx': ['mcp.json'],
};

/** Not a text field, or a search field, which has a look of its own. */
const OTHER_TYPES = /type="(?:checkbox|radio|file|search)"/;
const BOX = /(?<![\w:-])border(?![\w-]*-(?:0|transparent)(?![\w-]))(?![\w])/;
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

/** The lines of labels that set their own type over a text field. */
function handMadeLabels(source: string, allowed: string[] = []): number[] {
  return openingTags(source, 'label').flatMap(({ at, tag }) => {
    const inside = source.slice(at, source.indexOf('</label>', at));
    const other = /type=(?:"(?:checkbox|radio|search)"|\{)/.test(inside);
    const byHand = !other && LABEL_TYPE.test(classesOf(tag, source));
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

  it('finds a field built by hand', () => {
    expect(handMadeInputs('<input className="w-full rounded-lg border px-3" />')).toEqual([1]);
    expect(
      handMadeInputs("const FIELD =\n  'rounded-lg border';\n<textarea className={FIELD} />"),
    ).toEqual([3]);
    expect(handMadeInputs('<input className="ui-input border-transparent" />')).toEqual([]);
    expect(handMadeInputs('<input type="checkbox" className="border" />')).toEqual([]);
    expect(handMadeLabels('<label className="text-sm font-medium">Name</label>')).toEqual([1]);
    expect(handMadeLabels('<label className="sr-only">Name</label>')).toEqual([]);
    expect(
      handMadeLabels('<label className="text-secondary"><input type="checkbox" />On</label>'),
    ).toEqual([]);
  });
});
