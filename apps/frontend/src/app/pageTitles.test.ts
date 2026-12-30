// Every page names itself in the browser's tab (WCAG 2.4.2): in its own file, in a page it
// re-exports, or in a component it renders. This follows those a few components deep.

import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';

import { describe, expect, it } from 'vitest';

const SRC = path.resolve(__dirname, '..');
const APP = path.join(SRC, 'app');

// The pages that name nothing, and why.
const EXCEPTIONS: Record<string, string> = {
  '(agents)/admin/hosts/page.tsx': 'only redirects, to Servers, which names itself',
  '(agents)/admin/servers/[id]/[[...tab]]/page.tsx':
    'draws nothing: the layout around it draws the page, which names itself Servers',
  '(agents)/admin/[...missing]/page.tsx': 'only calls notFound(); admin/not-found.tsx names itself',
  '(agents)/admin/settings/(subjects)/page.tsx': 'drawn by its layout, which names itself',
  '(agents)/admin/settings/(subjects)/[subject]/page.tsx':
    'drawn by its layout, which names itself',
  '(agents)/admin/users/policy/page.tsx':
    'only redirects, to Settings or Security, which name themselves',
  '(agents)/settings/page.tsx': 'only redirects, to My settings, which names itself',
};

// Wrappers that name only their own waiting and refusal states.
const GATES = new Set(['LocalAccountGate']);

const NAMES = /\b(?:useDocumentTitle|useAdminTitle)\(|<DocumentTitle\b/;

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

function rendered(file: string, source: string): string[] {
  const imports = [
    ...source.matchAll(/^import\s+(?!type\b)([^;]*?)\s+from\s+'([^']+)'/gm),
    ...source.matchAll(/^const\s+(\w+)\s*=\s*dynamic\(\s*\(\)\s*=>\s*import\('([^']+)'\)/gm),
  ];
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
