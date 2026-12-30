// The order of the folders. layers.json names the layers, highest first, and the folders of each:
// `a/b` is all of a folder, `a/b/*` only the files directly in it. An import goes to a lower layer,
// or to a folder of the same layer from which no import leads back. `exceptions` are the imports
// against this, each with why it stays and what would have to change for it to go.
//
// CI runs this for every change to the web app because the reader it imports reads files, which
// `scripts/affected-unit-tests.mjs` takes as depending on anything.

import { dirname, relative, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { isUnitTest, listFiles, readModule } from '../../scripts/affected-unit-tests.mjs';
import { CODE_MODULE_PATTERN } from '../../test-discovery.mjs';
import { exceptions as reasons, layers } from './layers.json';

const SOURCE = resolve(__dirname, '..');
const TEST_SUPPORT = /^test\/|\/__tests__\/|Test(?:Support|Fixtures)\.tsx?$/;

interface Place {
  folder: string;
  /** 0 is the highest layer. */
  depth: number;
}

const places: Place[] = Object.values(layers).flatMap((folders, depth) =>
  folders.map((folder) => ({ folder, depth })),
);

function holds(folder: string, module: string): boolean {
  return folder.endsWith('/*')
    ? dirname(module) === folder.slice(0, -2)
    : module === folder || module.startsWith(`${folder}/`);
}

const named = (path: string) => relative(SOURCE, path).replaceAll('\\', '/');
const modules: string[] = listFiles(SOURCE)
  .filter((path: string) => CODE_MODULE_PATTERN.test(path) && !isUnitTest(path))
  .map(named)
  .filter((module: string) => !TEST_SUPPORT.test(module));
const placesOf = (module: string) => places.filter(({ folder }) => holds(folder, module));
const placeOf = new Map(modules.map((module) => [module, placesOf(module)[0]]));

/** The imports from one folder to another, each with the line `exceptions` would have for it. */
const imports = modules.flatMap((module) =>
  readModule(resolve(SOURCE, module)).imports.flatMap((path: string) => {
    const from = placeOf.get(module);
    const to = placeOf.get(named(path));
    return from && to && from !== to ? [{ from, to, line: `${module} -> ${named(path)}` }] : [];
  }),
);

const exceptions = Object.keys(reasons);
const excepted = new Set(exceptions);
/** The folders of its own layer that a folder imports, the exceptions aside. */
const beside = new Map<Place, Set<Place>>(places.map((place) => [place, new Set()]));
for (const { from, to, line } of imports) {
  if (from.depth === to.depth && !excepted.has(line)) beside.get(from)?.add(to);
}

function leadsTo(start: Place, goal: Place): boolean {
  const seen = new Set([start]);
  // A set also visits what is added to it on the way.
  for (const place of seen) beside.get(place)?.forEach((next) => seen.add(next));
  return seen.has(goal);
}

const againstOrder = imports.filter(
  ({ from, to }) => to.depth < from.depth || (to.depth === from.depth && leadsTo(to, from)),
);

describe('the order of imports', () => {
  it('has one place for every module, and no empty one', () => {
    expect(
      modules.filter((module) => placesOf(module).length !== 1),
      'Each of these needs one folder in layers.json that holds it.',
    ).toEqual([]);
    const used = new Set(placeOf.values());
    expect(
      places.filter((place) => !used.has(place)).map(({ folder }) => folder),
      'No module is in these folders of layers.json.',
    ).toEqual([]);
  });

  it('is kept by every import that is not listed', () => {
    expect(
      againstOrder.map(({ line }) => line).filter((line) => !excepted.has(line)),
      'These go to a higher layer, or lead back to a folder of their own layer. Move what both ' +
        'sides need to a lower layer, or pass it in. An import written in a comment counts too.',
    ).toEqual([]);
  });

  it('lists an import only while it is there and against the order', () => {
    const needed = new Set(againstOrder.map(({ line }) => line));
    expect(
      exceptions.filter((line) => !needed.has(line)),
      'Remove these lines from layers.json.',
    ).toEqual([]);
  });

  it('says of a listed import why it stays, and what would have to change', () => {
    expect(
      Object.entries(reasons).filter(([, reason]) => !/^\S.*\. Goes when \S.*\.$/.test(reason)),
      'Say why the import is needed, then "Goes when …": what would let it go.',
    ).toEqual([]);
  });

  it('goes to the module itself, not to an index file that loads all of a feature', () => {
    expect(
      modules.filter((module) => /^components\/features(\/[\w-]+){1,2}\/index\./.test(module)),
    ).toEqual([]);
  });

  // Two branches that change the list then rarely touch the same lines.
  it('lists them in order', () => {
    expect(exceptions).toEqual([...exceptions].sort());
  });
});
