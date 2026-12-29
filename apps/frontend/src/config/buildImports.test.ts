// The web image is built from this folder alone (deploy/control-plane/Dockerfile.web), and
// `next build` checks the types of every file but the tests. So only a test may import from the rest
// of the repository.

import { relative, sep } from 'node:path';
import { expect, it } from 'vitest';

import { listFiles, readModule, WEB_ROOT } from '../../scripts/affected-unit-tests.mjs';

/** What `next build` reports no type errors of. */
const TEST = /[\\/]__(?:tests|mocks)__[\\/]|(?<=[\\/.])(?:spec|test)\.[^\\/]+$/;

const named = (path: string) => relative(WEB_ROOT, path);

it('takes nothing from outside the web app, except in a test', () => {
  const outside = listFiles()
    .filter((path: string) => /\.tsx?$/.test(path) && !TEST.test(path))
    .flatMap((path: string) =>
      readModule(path)
        .imports.map(named)
        .filter((target: string) => target.startsWith(`..${sep}`))
        .map((target: string) => `${named(path)} -> ${target}`),
    );
  expect(outside, 'The image that is deployed cannot be built with these imports.').toEqual([]);
});
