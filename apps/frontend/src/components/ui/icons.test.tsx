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

test.each(names)('%s is hidden from a screen reader and drawn at the size asked for', (name) => {
  const Icon = icons[name];
  const { container, rerender } = render(<Icon className="text-muted" />);
  const svg = container.querySelector('svg')!;
  expect(svg).toHaveAttribute('aria-hidden', 'true');
  expect(svg).toHaveClass('h-4', 'w-4', 'shrink-0', 'text-muted');
  rerender(<Icon size={12} />);
  expect(container.querySelector('svg')).toHaveClass('h-3', 'w-3');
});

describe('shared parts are not drawn again by hand', () => {
  test('no file defines an icon this module has', () => {
    const own = new RegExp(`(?:function|const) (?:${names.join('|')}|RemoveIcon|Checkmark)\\b`);
    const copies = sources().filter(
      ({ file, text }) => file !== 'components/ui/icons.tsx' && own.test(text),
    );
    expect(copies.map(({ file }) => file)).toEqual([]);
  });

  test('every search input is a SearchField', () => {
    const inputs = sources().filter(({ text }) => /<input[^>]*type="search"/.test(text));
    expect(inputs.map(({ file }) => file)).toEqual([]);
  });
});
