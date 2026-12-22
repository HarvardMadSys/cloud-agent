import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
  isEntryPoint,
  outputLines,
  readModule,
  resolveSpecifier,
  selectTests,
  WEB_ROOT,
} from './affected-unit-tests.mjs';

const SCRIPT = join(WEB_ROOT, 'scripts/affected-unit-tests.mjs');
// The child runs outside this Vitest worker.
const childEnvironment = () =>
  Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('VITEST')));

// A small web app under <repository>/web, with the import shapes the selector
// has to follow.
const FILES = {
  'vitest.setup.ts': "import './src/setupHelper';\n",
  'src/setupHelper.ts': 'export const ready = true;\n',
  'src/a.ts': 'export const a = 1;\n',
  'src/b.ts': "import { a } from '@/a';\nexport const b = a + 1;\n",
  'src/c/index.ts': "export * from '../b.js';\n",
  'src/b.test.ts': "import { b } from './b';\n",
  'src/c.test.tsx': "import { b } from './c';\n",
  'src/lazy.test.ts': "it('loads', async () => { await import('./a'); });\n",
  'src/mocked.test.ts': "vi.mock('@/a', () => ({ a: 2 }));\nimport 'react';\n",
  'src/other.test.ts': "import { ready } from './setupHelper';\n",
  'src/alone.test.ts': "import { expect } from 'vitest';\n",
  'src/reads.ts': "import { readFileSync } from 'node:fs';\nexport const read = readFileSync;\n",
  'src/reads.test.ts': "import { read } from './reads';\n",
  'src/computed.ts': 'export const load = (name) => import(name);\n',
  'src/computed.test.ts': "import { load } from './computed';\n",
  'src/broken.test.ts': "import { gone } from './missing';\n",
  'e2e/flow.spec.ts': "import { a } from '../src/a';\n",
};

let repository;
let root;
const select = (...paths) => selectTests(paths, { root, repositoryRoot: repository });
// Run whatever changed: they read files or modules no import names.
const ALWAYS = ['src/broken.test.ts', 'src/computed.test.ts', 'src/reads.test.ts'];

beforeAll(() => {
  repository = mkdtempSync(join(tmpdir(), 'affected-unit-tests-'));
  root = join(repository, 'web');
  for (const [path, text] of Object.entries(FILES)) {
    mkdirSync(dirname(join(root, path)), { recursive: true });
    writeFileSync(join(root, path), text);
  }
  mkdirSync(join(repository, 'empty'));
  writeFileSync(join(repository, 'empty/vitest.setup.ts'), '');
  writeFileSync(join(repository, 'empty/a.test.ts'), '');
});

afterAll(() => {
  rmSync(repository, { recursive: true, force: true });
});

describe('affected unit tests', () => {
  it('selects the tests that import a changed module, directly or not', () => {
    const selection = select('web/src/a.ts');
    expect(selection.all).toBe(false);
    expect(selection.tests).toEqual(
      [
        'src/b.test.ts',
        'src/c.test.tsx',
        'src/lazy.test.ts',
        'src/mocked.test.ts',
        ...ALWAYS,
      ].sort(),
    );
    expect(selection.reasons['src/c.test.tsx']).toBe('imports web/src/a.ts');
  });

  it('selects a changed test and the ones that always run', () => {
    expect(select('web/src/alone.test.ts').tests).toEqual(['src/alone.test.ts', ...ALWAYS].sort());
  });

  it('never selects the browser tests, which Vitest does not run', () => {
    expect(select('web/e2e/flow.spec.ts').tests).toEqual(ALWAYS);
  });

  it('ignores a change outside the web app that nothing imports', () => {
    writeFileSync(join(repository, 'openapi.json'), '{}');
    expect(select('openapi.json').tests).toEqual(ALWAYS);
  });

  it('runs everything when the setup file or anything it imports changes', () => {
    expect(select('web/src/setupHelper.ts')).toMatchObject({ all: true });
    expect(select('web/vitest.setup.ts').reason).toContain('vitest.setup.ts');
  });

  it('runs everything when a module is deleted', () => {
    expect(select('web/src/a.ts', 'web/src/deleted.ts')).toEqual({
      all: true,
      reason: 'web/src/deleted.ts was deleted, and a test may still import it',
    });
  });

  it('resolves aliases, emitted extensions and index files, and leaves packages', () => {
    const importer = join(root, 'src/c/index.ts');
    expect(resolveSpecifier('../b.js', importer, root)).toBe(join(root, 'src/b.ts'));
    expect(resolveSpecifier('@/c', importer, root)).toBe(join(root, 'src/c/index.ts'));
    expect(resolveSpecifier('react', importer, root)).toBeNull();
    expect(resolveSpecifier('./nothing', importer, root)).toBeUndefined();
  });

  it('marks a module whose imports cannot all be read', () => {
    expect(readModule(join(root, 'src/computed.ts'), root).opaque).toBe(true);
    expect(readModule(join(root, 'src/reads.ts'), root).opaque).toBe(true);
    expect(readModule(join(root, 'src/broken.test.ts'), root).opaque).toBe(true);
    expect(readModule(join(root, 'src/b.ts'), root)).toEqual({
      imports: [join(root, 'src/a.ts')],
      opaque: false,
    });
  });

  it('runs as a command through a symbolic link', () => {
    const link = join(repository, 'linked-selector.mjs');
    symlinkSync(SCRIPT, link);
    const run = (...paths) =>
      spawnSync(process.execPath, [link, ...paths], { cwd: repository, encoding: 'utf8' }).stdout;
    expect(run('apps/frontend/vitest.setup.ts')).toBe('ALL\n');
    expect(run('apps/frontend/scripts/browser-test-ports.mjs')).toContain(
      'scripts/browser-test-ports.test.mjs\n',
    );
    expect(isEntryPoint(link, pathToFileURL(SCRIPT).href)).toBe(true);
    expect(isEntryPoint(join(root, 'src/a.ts'), pathToFileURL(SCRIPT).href)).toBe(false);
    expect(isEntryPoint(undefined, pathToFileURL(SCRIPT).href)).toBe(false);
  });

  it('prints NONE when no test can be affected', () => {
    const selection = selectTests([], {
      root: join(repository, 'empty'),
      repositoryRoot: repository,
    });
    expect(selection).toEqual({ all: false, tests: [], reasons: {} });
    expect(outputLines(selection)).toEqual(['NONE']);
    expect(outputLines({ all: true, reason: 'x' })).toEqual(['ALL']);
    expect(outputLines(select('web/src/alone.test.ts'))).toEqual(
      ['src/alone.test.ts', ...ALWAYS].sort(),
    );
  });

  // CI's Tests step runs a narrowed selection without --passWithNoTests, so
  // that a selection Vitest finds no file of fails instead of passing.
  it('relies on Vitest failing a run whose filters match no test file', () => {
    const vitest = (...args) =>
      spawnSync(
        process.execPath,
        [join(WEB_ROOT, 'node_modules/vitest/vitest.mjs'), 'run', ...args],
        {
          cwd: WEB_ROOT,
          env: childEnvironment(),
          encoding: 'utf8',
        },
      ).status;
    expect(vitest('--shard=1/2', 'no-such-test-file-anywhere')).not.toBe(0);
    expect(vitest('--shard=2/2', 'scripts/browser-test-ports.test.mjs')).not.toBe(0);
  }, 60_000);

  it('selects from the real web app', () => {
    const selection = selectTests(['apps/frontend/scripts/browser-test-ports.mjs']);
    expect(selection.all).toBe(false);
    expect(selection.tests).toContain('scripts/browser-test-ports.test.mjs');
    expect(selection.tests).toContain('scripts/affected-unit-tests.test.mjs');
    expect(selectTests(['apps/frontend/vitest.setup.ts']).all).toBe(true);
    expect(WEB_ROOT.endsWith(join('apps', 'frontend'))).toBe(true);
  });
});
