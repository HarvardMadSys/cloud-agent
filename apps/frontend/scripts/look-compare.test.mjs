import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';
import { afterEach, beforeEach, expect, it } from 'vitest';

import { compareLooks, FINISHED } from './look-compare.mjs';

let root;
beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'look-compare-'));
});
afterEach(() => rmSync(root, { recursive: true, force: true }));

function look(name, files) {
  const folder = join(root, name);
  mkdirSync(folder);
  for (const [file, content] of Object.entries({ ...files, [FINISHED]: '' }))
    writeFileSync(join(folder, file), content);
  return folder;
}
const button = (attributes) => `<main>\n <button ${attributes}>\n  "Save"\n`;

it('names a removed class once, with every place that lost it', async () => {
  const before = look('before', {
    'a.html': button('class="ui-button ui-button-primary"'),
    'b.html': button('class="mt-2 ui-button"'),
    'same.html': button('class="ui-button"'),
  });
  const after = look('after', {
    'a.html': button('class="ui-button-primary"'),
    'b.html': button('class="mt-2"'),
    'same.html': button('class="ui-button"'),
  });
  const { changes } = await compareLooks(before, after);
  expect([...changes]).toEqual([['class: -ui-button', ['a.html:2', 'b.html:2']]]);
});

it('allows only the change it is told to', async () => {
  const before = look('before', {
    'none.html': button('class="a"'),
    'submit.html': button('class="a" type="submit"'),
  });
  const after = look('after', {
    'none.html': button('class="a" type="button"'),
    'submit.html': button('class="a" type="button"'),
  });
  const { changes, allowed } = await compareLooks(before, after, ['type: added']);
  expect([...allowed.keys()]).toEqual(['type: added "button"']);
  expect([...changes.keys()]).toEqual(['type: "submit" became "button"']);
  expect((await compareLooks(before, after, ['type'])).changes.size).toBe(0);
});

it('does not allow a class that goes along with an allowed one', async () => {
  const before = look('before', {
    'alone.html': button('class="flex ui-button"'),
    'both.html': button('class="flex hover:flex ui-button"'),
  });
  const after = look('after', {
    'alone.html': button('class="ui-button"'),
    'both.html': button('class="hover:flex"'),
  });
  const { changes, allowed } = await compareLooks(before, after, ['class: -flex']);
  expect([...allowed.keys()]).toEqual(['class: -flex']);
  expect([...changes.keys()]).toEqual(['class: -flex -ui-button']);
});

it('says which element moved out of another, although its line reads the same', async () => {
  const before = look('before', { 'a.html': '<main>\n <button>\n  "Save"\n  <svg>\n   <path>\n' });
  const after = look('after', { 'a.html': '<main>\n <button>\n  "Save"\n <svg>\n  <path>\n' });
  const { changes } = await compareLooks(before, after);
  expect([...changes]).toEqual([
    ['<svg> moved 1 out', ['a.html:4']],
    ['<path> moved 1 out', ['a.html:5']],
  ]);
});

it('shows a space that went from beside an element', async () => {
  const before = look('before', { 'a.html': '<button>\n <svg>\n " Save"\n' });
  const after = look('after', { 'a.html': '<button>\n <svg>\n "Save"\n' });
  const { changes } = await compareLooks(before, after);
  expect([...changes.keys()]).toEqual(['" Save" became "Save"']);
});

it('compares when it is run through a link', () => {
  const before = look('before', { 'a.html': button('class="a"') });
  const after = look('after', { 'a.html': button('class="b"') });
  const link = join(root, 'compare.mjs');
  symlinkSync(fileURLToPath(new URL('look-compare.mjs', import.meta.url)), link);
  const { status, stdout } = spawnSync(process.execPath, [link, before, after], {
    encoding: 'utf8',
  });
  expect(stdout).toContain('class: -a +b');
  expect(status).toBe(1);
});

it('says which page only one look has, and refuses one that did not finish', async () => {
  const before = look('before', { 'a.html': '<main>\n', 'gone.html': '<main>\n' });
  const after = look('after', { 'a.html': '<main>\n' });
  const { missing } = await compareLooks(before, after);
  expect(missing).toEqual([`gone.html is only in ${before}`]);
  // The same screen failed in both, so that neither says it is missing.
  rmSync(join(before, FINISHED));
  await expect(compareLooks(before, after)).rejects.toThrow('holds no finished look');
});

it('refuses two finished looks without a page', async () => {
  await expect(compareLooks(look('before', {}), look('after', {}))).rejects.toThrow(
    'holds no pages',
  );
});

it('finds a change of colour in a picture, however faint, but not a few faint pixels', async () => {
  const picture = (shades) =>
    sharp(Buffer.from(shades), { raw: { width: 20, height: 20, channels: 1 } })
      .png()
      .toBuffer();
  const white = Array(400).fill(255);
  const before = look('before', {
    'area.png': await picture(white),
    'dots.png': await picture(white),
    'mark.png': await picture(white),
  });
  const after = look('after', {
    'area.png': await picture(white.map(() => 252)),
    'dots.png': await picture(white.with(41, 241)),
    'mark.png': await picture(white.with(41, 0)),
  });
  expect((await compareLooks(before, after)).pictures).toEqual([
    'area.png: 400 px in 20×20 at 0,0',
    'mark.png: 1 px in 1×1 at 1,2',
  ]);
});
