import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';
import { en } from './dictionaries/en';

// An area's English comes with the area's code (`english.ts`), and a string that has not come shows
// as its key. A type cannot say which strings a page has, so this reads the sources: from each
// component that the server starts, everything it imports is there before it renders, and must
// include the dictionary of every string that code names. A part behind an `import()` adds its own.

const SRC = resolve(__dirname, '../..');
const DICTIONARIES = join(SRC, 'lib/i18n/dictionaries');
const name = (path: string) => relative(SRC, path);

interface Module {
  client: boolean;
  /** What is imported to run; a type is not. */
  imports: string[];
  /** The names it imports. */
  names: string[];
  /** Each `import('...')`, with the exported constant it is written in. */
  lazy: { path: string; exported?: string }[];
  /** Strings that are a key, or the start of one: whole strings, and templates up to a value. */
  texts: string[];
  /** Names of properties: a key, if anything. */
  properties: string[];
}

function resolved(from: string, specifier: string): string | undefined {
  const base = specifier.startsWith('@/')
    ? join(SRC, specifier.slice(2))
    : specifier.startsWith('.')
      ? resolve(dirname(from), specifier)
      : undefined;
  if (!base) return undefined;
  return ['.ts', '.tsx', '/index.ts', '/index.tsx']
    .map((suffix) => base + suffix)
    .find((path) => existsSync(path));
}

/** An import or export of nothing but types is dropped from the program. */
function typesOnly(node: ts.ImportDeclaration | ts.ExportDeclaration): boolean {
  if (ts.isExportDeclaration(node)) return node.isTypeOnly;
  const clause = node.importClause;
  if (!clause) return false;
  if (clause.isTypeOnly) return true;
  const names = clause.namedBindings;
  return (
    !clause.name &&
    names !== undefined &&
    ts.isNamedImports(names) &&
    names.elements.every((element) => element.isTypeOnly)
  );
}

function read(path: string): Module {
  const source = ts.createSourceFile(path, readFileSync(path, 'utf8'), ts.ScriptTarget.Latest);
  const found: Module = {
    client: false,
    imports: [],
    names: [],
    lazy: [],
    texts: [],
    properties: [],
  };
  const [first] = source.statements;
  found.client =
    first !== undefined &&
    ts.isExpressionStatement(first) &&
    ts.isStringLiteral(first.expression) &&
    first.expression.text === 'use client';
  let exported: string | undefined;
  const visit = (node: ts.Node) => {
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
      const target = node.moduleSpecifier as ts.StringLiteral | undefined;
      const to = target && !typesOnly(node) ? resolved(path, target.text) : undefined;
      if (to) found.imports.push(to);
      const names = ts.isImportDeclaration(node) && node.importClause?.namedBindings;
      if (names && ts.isNamedImports(names)) {
        found.names.push(
          ...names.elements.map((element) => (element.propertyName ?? element.name).text),
        );
      }
      if (target) return;
    }
    if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
      const [target] = node.arguments;
      const to = target && ts.isStringLiteralLike(target) ? resolved(path, target.text) : undefined;
      if (to) found.lazy.push({ path: to, exported });
      return;
    }
    // `typeof import('...')` runs nothing.
    if (ts.isImportTypeNode(node)) return;
    if (ts.isStringLiteralLike(node) || ts.isTemplateHead(node)) found.texts.push(node.text);
    if (ts.isPropertyAssignment(node) && ts.isStringLiteral(node.name)) {
      found.properties.push(node.name.text);
      visit(node.initializer);
      return;
    }
    ts.forEachChild(node, visit);
  };
  for (const statement of source.statements) {
    const constant =
      ts.isVariableStatement(statement) &&
      statement.modifiers?.some(({ kind }) => kind === ts.SyntaxKind.ExportKeyword) &&
      statement.declarationList.declarations[0].name;
    exported = constant && ts.isIdentifier(constant) ? constant.text : undefined;
    visit(statement);
  }
  return found;
}

const modules = new Map<string, Module>();
function moduleAt(path: string): Module {
  let found = modules.get(path);
  if (!found) modules.set(path, (found = read(path)));
  return found;
}

function everyImport(starts: string[]): Set<string> {
  const seen = new Set(starts);
  for (const path of seen) for (const next of moduleAt(path).imports) seen.add(next);
  return seen;
}

/** The keys of a dictionary, and of those it puts together. */
function keysIn(path: string): string[] {
  const parts = moduleAt(path).imports.filter((part) => dirname(part) === DICTIONARIES);
  const own = [...readFileSync(path, 'utf8').matchAll(/^ {2}'([\w.-]+)':/gm)];
  return [...own.map((match) => match[1]), ...parts.flatMap(keysIn)];
}

/** The keys an area's dictionary adds, by the dictionary's path. */
const areas = new Map<string, string[]>(
  readdirSync(DICTIONARIES)
    .map((file) => join(DICTIONARIES, file))
    .filter((path) => moduleAt(path).imports.includes(join(SRC, 'lib/i18n/english.ts')))
    .map((path) => [path, keysIn(path)]),
);
const areaOf = new Map([...areas].flatMap(([path, keys]) => keys.map((key) => [key, path])));

/** The area strings a text names: itself, else all it could be the start of. */
function named(text: string): string[] {
  if (Object.hasOwn(en, text)) return areaOf.has(text) ? [text] : [];
  if (!text.includes('.')) return [];
  return [...areaOf.keys()].filter((key) => key.startsWith(text));
}

function said(paths: Iterable<string>): Map<string, string> {
  const found = new Map<string, string>();
  for (const path of paths) {
    if (dirname(path) === DICTIONARIES) continue;
    for (const text of moduleAt(path).texts) for (const key of named(text)) found.set(key, path);
    for (const key of moduleAt(path).properties) if (areaOf.has(key)) found.set(key, path);
  }
  return found;
}

const ROUTE_FILE = /^(?:page|layout|template|error|not-found|loading|global-error)\.tsx$/;
function routeFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return routeFiles(path);
    return ROUTE_FILE.test(entry.name) ? [path] : [];
  });
}

/** The client components a server file hands over to, and the server's own part of the way. */
function handOver(start: string): { server: Set<string>; clients: Set<string> } {
  const server = new Set<string>();
  const clients = new Set<string>();
  const visit = (path: string) => {
    if (moduleAt(path).client) clients.add(path);
    else if (!server.has(path)) {
      server.add(path);
      moduleAt(path).imports.forEach(visit);
    }
  };
  visit(start);
  return { server, clients };
}

/** A client layout has run before it renders the page inside it. */
function layoutsAround(routeFile: string): string[] {
  const found: string[] = [];
  for (let at = dirname(routeFile); at.startsWith(SRC); at = dirname(at)) {
    const layout = join(at, 'layout.tsx');
    if (layout !== routeFile && existsSync(layout) && moduleAt(layout).client) found.push(layout);
  }
  return found;
}

/**
 * What `start` and the parts it loads on its own say without the dictionary. A part has what the
 * page that loads it has, so `present` goes with it. `asked` collects what was looked at, and
 * `around` is the way to a part, so that two that load each other end.
 */
function missing(
  start: string,
  present: ReadonlySet<string>,
  asked = new Set<string>(),
  around: string[] = [],
): string[] {
  if (around.includes(start)) return [];
  asked.add(start);
  const own = everyImport([start]);
  const there = new Set([...present, ...own]);
  const lacks = [...said(own)]
    .filter(([key]) => !there.has(areaOf.get(key)!))
    .map(([key, path]) => `${name(path)} says ${key} without ${name(areaOf.get(key)!)}`);
  // A file of several lazy parts is shared by pages that each show some of them.
  const names = new Set([...own].flatMap((path) => moduleAt(path).names));
  const parts = [...own]
    .flatMap((path) => moduleAt(path).lazy)
    .filter(({ exported }) => exported === undefined || names.has(exported));
  return [
    ...lacks,
    ...parts.flatMap(({ path }) => missing(path, there, asked, [...around, start])),
  ];
}

const routes = routeFiles(join(SRC, 'app'));
const reached = new Set(routes);
for (const path of reached) {
  for (const lazy of moduleAt(path).lazy) reached.add(lazy.path);
  for (const next of moduleAt(path).imports) reached.add(next);
}

describe("an area's English strings", () => {
  it('are each in one dictionary, which a page can have', () => {
    const shell = keysIn(join(DICTIONARIES, 'shell.ts'));
    expect([...shell, ...[...areas.values()].flat()].sort()).toEqual(Object.keys(en).sort());
  });

  it('are found where they are said', () => {
    expect(areas.size).toBeGreaterThan(20);
    // A name put together from parts begins with one, so a string found nowhere is unused, or is
    // named in a way that the checks below cannot see.
    const texts = [...reached]
      .filter((path) => dirname(path) !== DICTIONARIES)
      .flatMap((path) => [...moduleAt(path).texts, ...moduleAt(path).properties])
      .filter((text) => text.includes('.'));
    const begun = new Set(texts);
    const found = (key: string) =>
      begun.has(key) || texts.some((text) => key.startsWith(text) && text.length > 3);
    expect([...areaOf.keys()].filter((key) => !found(key))).toEqual([]);
  });

  it('are there for every page', () => {
    const lacking = routes.flatMap((path) => {
      const { server, clients } = handOver(path);
      const outer = everyImport(layoutsAround(path));
      // The server's own part imports nothing into the page, and a `.server.ts` file sends the
      // strings it names.
      const names = [...server].filter((file) => !file.endsWith('.server.ts'));
      const passedOn = [...said(names).keys()].filter((key) => !outer.has(areaOf.get(key)!));
      const strings = [...passedOn, ...[...clients].flatMap((client) => missing(client, outer))];
      return strings.length > 0 ? [{ page: name(path), strings }] : [];
    });
    expect(lacking).toEqual([]);
  });

  it('are looked for in every part loaded on its own', () => {
    const asked = new Set<string>();
    for (const path of routes) {
      for (const client of handOver(path).clients) missing(client, new Set(), asked);
    }
    const parts = [...reached]
      .flatMap((path) => moduleAt(path).lazy.map((lazy) => lazy.path))
      .filter((path) => dirname(path) !== DICTIONARIES);
    expect(parts.length).toBeGreaterThan(5);
    expect(parts.filter((path) => !asked.has(path)).map(name)).toEqual([]);
  });

  it('do not all come with every page', () => {
    // The whole set is for its types, and for tests.
    const importers = [...reached].filter((path) =>
      moduleAt(path).imports.includes(join(DICTIONARIES, 'en.ts')),
    );
    expect(importers.map(name)).toEqual([]);
  });
});
