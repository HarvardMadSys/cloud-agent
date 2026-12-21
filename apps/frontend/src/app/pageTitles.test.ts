// Every page names itself in the browser's tab, through `useDocumentTitle` or
// `<DocumentTitle>` (`components/DocumentTitle.tsx`): tabs, history and screen
// readers tell pages apart by their titles (WCAG 2.4.2). The root layout's
// title is the site's name alone, so a page that names nothing is one more tab
// called only that. A page names itself in its own file, in a page it
// re-exports, or in a component it renders, such as `SettingsPage` or
// `AdminNavigation`; this follows those a few components deep.

import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';

import { describe, expect, it } from 'vitest';

const SRC = path.resolve(__dirname, '..');
const APP = path.join(SRC, 'app');

// The pages that name nothing, and why.
const EXCEPTIONS: Record<string, string> = {
  '(agents)/admin/page.tsx': 'only redirects, to Users, which names itself',
  '(agents)/admin/servers/page.tsx': 'only redirects, to Servers, which names itself',
  '(agents)/admin/[...missing]/page.tsx': 'only calls notFound(); admin/not-found.tsx names itself',
  '(agents)/settings/page.tsx': 'only redirects, to My settings, which names itself',
};

// Wrappers that name only their own waiting and refusal states, not the page
// they let through.
const GATES = new Set(['LocalAccountGate']);

const NAMES = /\buseDocumentTitle\(|<DocumentTitle\b/;

function pages(dir = APP): string[] {
  return readdirSync(dir).flatMap((name) => {
    const file = path.join(dir, name);
    if (statSync(file).isDirectory()) return pages(file);
    return /^(page|not-found|error|global-error)\.tsx$/.test(name) ? [file] : [];
  });
}

function resolve(from: string, specifier: string): string | null {
  const base = specifier.startsWith('@/')
    ? path.join(SRC, specifier.slice(2))
    : specifier.startsWith('.')
      ? path.resolve(path.dirname(from), specifier)
      : null;
  if (!base) return null;
  const candidates = ['', '.tsx', '.ts', '/index.tsx', '/index.ts'].map((end) => base + end);
  return candidates.find((file) => existsSync(file) && statSync(file).isFile()) ?? null;
}

/** The project's own modules of the components `source` renders. */
function rendered(file: string, source: string): string[] {
  const imports = [...source.matchAll(/^import\s+(?!type\b)([^;]*?)\s+from\s+'([^']+)'/gm)];
  const tags = new Set(
    [...source.matchAll(/(?:^|[\s({>?:&|])<([A-Z]\w*)/gm)].map(([, tag]) => tag),
  );
  return [...tags]
    .filter((tag) => !GATES.has(tag))
    .flatMap((tag) => {
      const found = imports.find(([, names]) => new RegExp(`\\b${tag}\\b`).test(names));
      const target = found && resolve(file, found[2]);
      return target ? [target] : [];
    });
}

function namesItself(file: string, depth = 2): boolean {
  const source = readFileSync(file, 'utf8');
  if (NAMES.test(source)) return true;
  const reexported = /export\s*\{\s*default\s*\}\s*from\s*'([^']+)'/.exec(source);
  const page = reexported && resolve(file, reexported[1]);
  if (page) return namesItself(page, depth);
  return depth > 0 && rendered(file, source).some((child) => namesItself(child, depth - 1));
}

const route = (file: string) => path.relative(APP, file).split(path.sep).join('/');

describe('page titles', () => {
  it('are given by every page', () => {
    const found = pages().map(route);
    expect(found).toContain('(agents)/[jobId]/page.tsx');
    const untitled = found.filter(
      (page) => !(page in EXCEPTIONS) && !namesItself(path.join(APP, page)),
    );
    expect(untitled).toEqual([]);
  });

  it('are left out only by pages that exist and name nothing', () => {
    for (const page of Object.keys(EXCEPTIONS)) {
      const file = path.join(APP, page);
      expect(existsSync(file), page).toBe(true);
      expect(namesItself(file), page).toBe(false);
    }
  });
});
