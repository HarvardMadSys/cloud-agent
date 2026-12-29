import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import sharp from 'sharp';
import { afterEach, beforeEach, expect, it } from 'vitest';

import { compareLooks } from './look-compare.mjs';

let root;
beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'look-compare-'));
});
afterEach(() => rmSync(root, { recursive: true, force: true }));

function look(name, files) {
  const folder = join(root, name);
  mkdirSync(folder);
  for (const [file, content] of Object.entries(files)) writeFileSync(join(folder, file), content);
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

it('says which page only one look has, and refuses a folder without any', async () => {
  const before = look('before', { 'a.html': '<main>\n', 'gone.html': '<main>\n' });
  const after = look('after', { 'a.html': '<main>\n' });
  const { missing } = await compareLooks(before, after);
  expect(missing).toEqual([`gone.html is only in ${before}`]);
  await expect(compareLooks(before, look('empty', {}))).rejects.toThrow('holds no look');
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
