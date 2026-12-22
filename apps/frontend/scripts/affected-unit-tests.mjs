#!/usr/bin/env node
//
// The Vitest files a pull request's changes can affect.
//
//   node scripts/affected-unit-tests.mjs <changed path>...
//
// Paths are relative to the repository root, as `git diff --name-only` prints
// them. Prints the test files to run, one per line and relative to
// apps/frontend/, `ALL` when every test has to run, or `NONE` when no test can
// be affected. The reason goes to stderr, so CI's log says why. CI fails on
// any other output, an empty one included.
//
// A test is affected when it, or a module it imports directly or through other
// modules, changed. Vitest has this as `vitest related`, but it builds the
// graph by transforming every test file and everything they import before it
// runs anything: 78 s of a 98 s run for one changed module on a busy 16-core
// machine, most of what selecting saves. The imports are read here from the
// source text instead, in about a second, and the reading errs towards running
// more:
//
// - A specifier this cannot resolve, and an import whose specifier is not a
//   string literal, make every test that imports that module run.
// - A module that reads files or starts processes (`node:fs`,
//   `node:child_process`, `import.meta.glob`) depends on files no import
//   names, so every test that imports it runs, whatever changed. Such tests
//   read every page, every stylesheet or next.config.js.
// - The setup file runs before every test, so a change to it or to anything it
//   imports runs them all. So does a deleted module: the tests that still
//   import it are not in the graph any more.
//
// The classifier (scripts/ci_affected.py) sends every other kind of change,
// such as the package lock or a configuration file, to the full suite before
// this runs.

import { existsSync, readdirSync, readFileSync, realpathSync, statSync } from 'node:fs';
import { dirname, extname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  CODE_MODULE_PATTERN,
  TEST_MODULE_PATTERN,
  VITEST_TEST_DIRECTORIES_TO_SKIP,
} from '../test-discovery.mjs';

export const WEB_ROOT = resolve(import.meta.dirname, '..');
const REPOSITORY_ROOT = resolve(WEB_ROOT, '../..');
const SETUP_FILE = 'vitest.setup.ts';

const RESOLVE_EXTENSIONS = ['.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.mts', '.cts', '.json'];
// An ES module may name a TypeScript source by its emitted extension.
const EMITTED_EXTENSIONS = {
  '.js': ['.ts', '.tsx'],
  '.jsx': ['.tsx'],
  '.mjs': ['.mts'],
  '.cjs': ['.cts'],
};

const SPECIFIER_PATTERNS = [
  // import x from '…', import { x } from '…', export * from '…'
  /\bfrom\s*(['"])([^'"\n]+)\1/g,
  // import '…'
  /\bimport\s*(['"])([^'"\n]+)\1/g,
  // import('…'), require('…')
  /\b(?:import|require)\s*\(\s*(['"])([^'"\n]+)\1\s*[,)]/g,
  // vi.mock('…'), vi.importActual('…') and the rest of the module mocks
  /\bvi\s*\.\s*(?:mock|doMock|unmock|doUnmock|importActual|importMock)\s*\(\s*(['"])([^'"\n]+)\1/g,
  // new URL('…', import.meta.url)
  /\bnew\s+URL\s*\(\s*(['"])([^'"\n]+)\1\s*,\s*import\.meta\.url/g,
];
// A dynamic import or require whose argument is not a plain string literal.
const COMPUTED_IMPORT = /\b(?:import|require)\s*\(\s*(?!['"][^'"\n]*['"]\s*[,)])/;
const READS_FILES = [
  /['"](?:node:)?fs(?:\/promises)?['"]/,
  /['"](?:node:)?child_process['"]/,
  /\bimport\.meta\.glob\b/,
];

/** Every file under the web app that Vitest could reach, skipping what it skips. */
export function listFiles(root = WEB_ROOT) {
  const skipped = new Set(VITEST_TEST_DIRECTORIES_TO_SKIP);
  const files = [];
  const walk = (directory) => {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      const path = join(directory, entry.name);
      if (entry.isDirectory()) {
        if (!skipped.has(entry.name)) walk(path);
      } else if (entry.isFile()) {
        files.push(path);
      }
    }
  };
  walk(root);
  return files.sort();
}

/** Whether Vitest runs this file: a test module outside e2e/. */
export function isUnitTest(path, root = WEB_ROOT) {
  const local = relative(root, path).split(sep).join('/');
  return TEST_MODULE_PATTERN.test(local) && !local.startsWith('e2e/');
}

function isFile(path) {
  try {
    return statSync(path).isFile();
  } catch {
    return false;
  }
}

/** The file a specifier names, `null` for a package, `undefined` when nothing matches. */
export function resolveSpecifier(specifier, importer, root = WEB_ROOT) {
  const bare = specifier.replace(/[?#].*$/, '');
  let base;
  if (bare.startsWith('@/')) base = join(root, 'src', bare.slice(2));
  else if (bare.startsWith('./') || bare.startsWith('../') || bare === '.' || bare === '..') {
    base = resolve(dirname(importer), bare);
  } else if (bare.startsWith('/')) return undefined;
  else return null;
  const candidates = [base, ...RESOLVE_EXTENSIONS.map((extension) => base + extension)];
  for (const replacement of EMITTED_EXTENSIONS[extname(base)] ?? []) {
    candidates.push(base.slice(0, -extname(base).length) + replacement);
  }
  candidates.push(...RESOLVE_EXTENSIONS.map((extension) => join(base, `index${extension}`)));
  return candidates.find(isFile);
}

/** What one module imports, and whether its dependencies can be read from its text. */
export function readModule(path, root = WEB_ROOT) {
  const source = readFileSync(path, 'utf8');
  const imports = new Set();
  let opaque = COMPUTED_IMPORT.test(source) || READS_FILES.some((pattern) => pattern.test(source));
  for (const pattern of SPECIFIER_PATTERNS) {
    for (const match of source.matchAll(pattern)) {
      const target = resolveSpecifier(match[2], path, root);
      if (target === undefined) opaque = true;
      else if (target !== null) imports.add(target);
    }
  }
  return { imports: [...imports], opaque };
}

/** The import graph of every code module, the ones outside the app it imports included. */
export function buildGraph(root = WEB_ROOT) {
  const modules = new Map();
  const pending = listFiles(root).filter((path) => CODE_MODULE_PATTERN.test(path));
  while (pending.length > 0) {
    const path = pending.pop();
    if (modules.has(path)) continue;
    const read = readModule(path, root);
    modules.set(path, read);
    for (const target of read.imports) {
      if (!modules.has(target) && CODE_MODULE_PATTERN.test(target)) pending.push(target);
    }
  }
  return modules;
}

function dependentsOf(modules) {
  const dependents = new Map();
  for (const [path, { imports }] of modules) {
    for (const target of imports) {
      if (!dependents.has(target)) dependents.set(target, new Set());
      dependents.get(target).add(path);
    }
  }
  return dependents;
}

function closure(starts, edges) {
  const seen = new Set(starts);
  const pending = [...starts];
  while (pending.length > 0) {
    for (const next of edges(pending.pop())) {
      if (!seen.has(next)) {
        seen.add(next);
        pending.push(next);
      }
    }
  }
  return seen;
}

/**
 * The tests to run for these changed paths (relative to the repository root).
 *
 * Returns `{ all: true, reason }` when every test has to run, and otherwise
 * `{ all: false, tests, reasons }`, the tests relative to the web app.
 */
export function selectTests(changed, { root = WEB_ROOT, repositoryRoot = REPOSITORY_ROOT } = {}) {
  const modules = buildGraph(root);
  const changedPaths = changed.map((path) => resolve(repositoryRoot, path));
  const deleted = changedPaths.filter((path) => !existsSync(path));
  if (deleted.length > 0) {
    return {
      all: true,
      reason: `${relative(repositoryRoot, deleted[0])} was deleted, and a test may still import it`,
    };
  }
  const setup = join(root, SETUP_FILE);
  const setupModules = closure([setup], (path) => modules.get(path)?.imports ?? []);
  const touchesSetup = changedPaths.find((path) => setupModules.has(path));
  if (touchesSetup) {
    return {
      all: true,
      reason: `${relative(repositoryRoot, touchesSetup)} runs before every test (${SETUP_FILE})`,
    };
  }

  const dependents = dependentsOf(modules);
  const upward = (path) => dependents.get(path) ?? [];
  const tests = new Map();
  const add = (path, reason) => {
    if (isUnitTest(path, root) && !tests.has(path)) tests.set(path, reason);
  };
  for (const path of changedPaths) {
    for (const reached of closure([path], upward)) {
      add(reached, `imports ${relative(repositoryRoot, path)}`);
    }
  }
  const opaque = [...modules].filter(([, read]) => read.opaque).map(([path]) => path);
  for (const path of opaque) {
    for (const reached of closure([path], upward)) {
      add(reached, `depends on files no import names (${relative(root, path)})`);
    }
  }
  const relativeTests = [...tests.keys()].map((path) => relative(root, path).split(sep).join('/'));
  return {
    all: false,
    tests: relativeTests.sort(),
    reasons: Object.fromEntries(
      [...tests].map(([path, reason]) => [relative(root, path).split(sep).join('/'), reason]),
    ),
  };
}

/** What the command prints for a selection: `ALL`, `NONE` or the test files. */
export function outputLines(selection) {
  if (selection.all) return ['ALL'];
  return selection.tests.length === 0 ? ['NONE'] : selection.tests;
}

function main(argv) {
  const selection = selectTests(argv);
  if (selection.all) {
    console.error(`every unit test runs: ${selection.reason}`);
  } else if (selection.tests.length === 0) {
    console.error(`no unit test can be affected by ${argv.length} changes`);
  } else {
    console.error(
      `${selection.tests.length} unit test files can be affected by ${argv.length} changes:`,
    );
    for (const test of selection.tests) console.error(`  ${test}: ${selection.reasons[test]}`);
  }
  for (const line of outputLines(selection)) console.log(line);
}

/** Whether Node runs this file as its entry point, through a symbolic link or not. */
export function isEntryPoint(argv1 = process.argv[1], moduleUrl = import.meta.url) {
  if (!argv1) return false;
  try {
    return realpathSync(argv1) === realpathSync(fileURLToPath(moduleUrl));
  } catch {
    return false;
  }
}

if (isEntryPoint()) {
  main(process.argv.slice(2));
}
