import {
  existsSync,
  lstatSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { afterEach, beforeEach, expect, it } from 'vitest';

import { KEPT_DAYS, KEPT_RELEASES, keepReleaseFiles } from './keep-release-files.mjs';

const DAY = 86_400_000;
let root;
let kept;

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'keep-release-files-'));
  kept = join(root, 'kept');
});
afterEach(() => rmSync(root, { recursive: true, force: true }));

/** A release's own container: its folder holds nothing but its own files. */
function container(release, names) {
  const served = join(root, `${release}-${readdirSync(root).length}`);
  for (const name of names) {
    mkdirSync(dirname(join(served, name)), { recursive: true });
    writeFileSync(join(served, name), `${name} of ${release}`);
  }
  return { release, served };
}
const start = (made, now = 0) => keepReleaseFiles({ ...made, kept, now });
const text = ({ served }, name) => readFileSync(join(served, name), 'utf8');

it('serves the files of the release before beside its own', () => {
  start(container('one', ['chunks/app/[jobId]/page-1.js', 'chunks/shared.js']));
  const two = container('two', ['chunks/app/[jobId]/page-2.js', 'chunks/shared.js']);
  expect(start(two)).toBe(1);
  expect(text(two, 'chunks/app/[jobId]/page-1.js')).toBe('chunks/app/[jobId]/page-1.js of one');
  expect(text(two, 'chunks/app/[jobId]/page-2.js')).toBe('chunks/app/[jobId]/page-2.js of two');
  // Its own, whatever an earlier release had under the name.
  expect(text(two, 'chunks/shared.js')).toBe('chunks/shared.js of two');
});

it('counts the days from when a release was replaced, not from its own start', () => {
  start(container('one', ['1.js']), 0);
  start(container('two', ['2.js']), 100 * DAY);
  const three = container('three', ['3.js']);
  start(three, (100 + KEPT_DAYS) * DAY - 1);
  expect(existsSync(join(three.served, '1.js'))).toBe(true);

  const four = container('four', ['4.js']);
  start(four, (100 + KEPT_DAYS) * DAY);
  expect(existsSync(join(four.served, '1.js'))).toBe(false);
  expect(existsSync(join(four.served, '2.js'))).toBe(true);
  expect(readdirSync(join(kept, 'files')).sort()).toEqual(['2.js', '3.js', '4.js']);
});

it('keeps a limited number of releases', () => {
  for (let n = 0; n <= KEPT_RELEASES; n += 1) start(container(`r${n}`, [`${n}.js`]), n);
  const last = container('last', ['last.js']);
  expect(start(last, 99)).toBe(KEPT_RELEASES);
  expect(existsSync(join(last.served, '0.js'))).toBe(false);
  expect(existsSync(join(last.served, '1.js'))).toBe(true);
});

it('starts again in the same container, and goes back to an earlier release', () => {
  const one = container('one', ['1.js']);
  start(one);
  const two = container('two', ['2.js']);
  start(two);
  expect(start(two)).toBe(1);
  expect(lstatSync(join(two.served, '1.js')).isSymbolicLink()).toBe(true);
  // The link is not a file of its own.
  expect(JSON.parse(readFileSync(join(kept, 'releases.json'), 'utf8')).at(-1).files).toEqual([
    '2.js',
  ]);

  const again = container('one', ['1.js']);
  expect(start(again)).toBe(1);
  expect(text(again, '2.js')).toBe('2.js of two');
});

it('leaves out entries of the list that are no releases', () => {
  start(container('one', ['1.js']));
  const list = join(kept, 'releases.json');
  const good = JSON.parse(readFileSync(list, 'utf8'));
  const bad = [null, {}, 7, { id: 'x' }, { id: 'x', files: [null] }, { files: ['1.js'] }];
  writeFileSync(list, JSON.stringify([...bad, ...good]));
  const two = container('two', ['2.js']);
  expect(start(two)).toBe(1);
  expect(text(two, '1.js')).toBe('1.js of one');
  expect(JSON.parse(readFileSync(list, 'utf8')).map(({ id }) => id)).toEqual(['one', 'two']);

  for (const none of ['{}', 'null', '[null]', '[{}]']) {
    writeFileSync(list, none);
    expect(start(container('three', ['3.js']))).toBe(0);
  }
});

it('goes on from a list it cannot read, and past a file that is gone', () => {
  start(container('one', ['1.js', 'lost.js']));
  rmSync(join(kept, 'files/lost.js'));
  const two = container('two', ['2.js']);
  start(two);
  expect(existsSync(join(two.served, '1.js'))).toBe(true);
  expect(readdirSync(two.served).sort()).toEqual(['1.js', '2.js']);

  writeFileSync(join(kept, 'releases.json'), '{"half');
  const three = container('three', ['3.js']);
  expect(start(three)).toBe(0);
  expect(text(three, '3.js')).toBe('3.js of three');
});
