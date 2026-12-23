// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';

import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, test } from 'vitest';

import * as icons from './icons';

afterEach(cleanup);

const names = Object.keys(icons) as (keyof typeof icons)[];
const SOURCE = path.resolve(__dirname, '../..');
// The home page's picture of the product draws its own, at the picture's scale.
const OWN_DRAWINGS = 'components/features/landing/';

function sources(): { file: string; text: string }[] {
  return readdirSync(SOURCE, { recursive: true, encoding: 'utf8' })
    .map((file) => file.split(path.sep).join('/'))
    .filter((file) => file.endsWith('.tsx') && !/\.test\.tsx$/.test(file))
    .filter((file) => !file.startsWith(OWN_DRAWINGS))
    .map((file) => ({ file, text: readFileSync(path.join(SOURCE, file), 'utf8') }));
}

test('every icon is hidden from a screen reader and drawn at the size asked for', () => {
  for (const name of names) {
    const Icon = icons[name];
    const { container, rerender } = render(<Icon className="text-muted" />);
    const svg = container.querySelector('svg')!;
    expect.soft(svg, name).toHaveAttribute('aria-hidden', 'true');
    expect.soft(svg, name).toHaveClass('h-4', 'w-4', 'shrink-0', 'text-muted');
    rerender(<Icon size={12} />);
    expect.soft(container.querySelector('svg'), name).toHaveClass('h-3', 'w-3');
  }
});

// The whole tag, past the `>` of an arrow function in it.
const SEARCH_INPUT = /<input\b(?:(?!\/>)[\s\S])*?\btype=(?:"search"|\{'search'\})/;

describe('shared parts are not drawn again by hand', () => {
  test('no file defines an icon this module has', () => {
    const own = new RegExp(`(?:function|const) (?:${names.join('|')}|RemoveIcon|Checkmark)\\b`);
    const copies = sources().filter(
      ({ file, text }) => file !== 'components/ui/icons.tsx' && own.test(text),
    );
    expect(copies.map(({ file }) => file)).toEqual([]);
  });

  test('a search input is found wherever its type stands in the tag', () => {
    expect('<input type="search" />').toMatch(SEARCH_INPUT);
    expect('<input\n onChange={(event) => find(event.target.value)}\n type="search"\n/>').toMatch(
      SEARCH_INPUT,
    );
    expect('<input type="text" /><SearchField type="search" />').not.toMatch(SEARCH_INPUT);
  });

  test('every search input is a SearchField', () => {
    const inputs = sources().filter(({ text }) => SEARCH_INPUT.test(text));
    expect(inputs.map(({ file }) => file)).toEqual([]);
  });
});
