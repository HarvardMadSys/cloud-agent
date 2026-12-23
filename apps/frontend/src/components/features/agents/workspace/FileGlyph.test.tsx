// @vitest-environment jsdom

import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { FileGlyph, glyphFor } from './FileGlyph';

afterEach(cleanup);

describe('glyphFor', () => {
  it('names well-known files by their whole name', () => {
    for (const [name, glyph] of [
      ['README.md', 'info'],
      ['README.zh.md', 'info'],
      ['readme', 'info'],
      ['CHANGELOG.md', 'clock'],
      ['HISTORY', 'clock'],
      ['LICENSE', 'key'],
      ['licence.txt', 'key'],
      ['COPYING', 'key'],
      ['NOTICE', 'key'],
      ['.env', 'sliders'],
      ['.env.local', 'sliders'],
      ['.gitignore', 'diamond'],
      ['.gitattributes', 'diamond'],
      ['.dockerignore', 'diamond'],
      ['.editorconfig', 'sliders'],
      ['Dockerfile', 'terminal'],
      ['Makefile', 'terminal'],
    ]) {
      expect.soft(glyphFor(name), name).toBe(glyph);
    }
  });

  it('checks the whole name before the extension', () => {
    expect(glyphFor('LICENSE.md')).toBe('key');
    expect(glyphFor('changelog.json')).toBe('clock');
  });

  it('names the others by their extension', () => {
    for (const [name, glyph] of [
      ['index.tsx', 'code'],
      ['main.py', 'code'],
      ['package.json', 'braces'],
      ['config.yml', 'braces'],
      ['pyproject.toml', 'gear'],
      ['package-lock.lock', 'lock'],
      ['server.pem', 'lock'],
      ['notes.md', 'doc'],
      ['build.log', 'doc'],
      ['setup.sh', 'terminal'],
      ['rows.csv', 'table'],
      ['schema.sql', 'table'],
      ['logo.png', 'image'],
      ['paper.pdf', 'image'],
    ]) {
      expect.soft(glyphFor(name), name).toBe(glyph);
    }
  });

  it('ignores the case of the name and the extension', () => {
    expect(glyphFor('Logo.PNG')).toBe('image');
    expect(glyphFor('ReadMe.txt')).toBe('info');
  });

  it('reads the extension after the last dot', () => {
    expect(glyphFor('archive.tar.gz')).toBe('plain');
    expect(glyphFor('types.d.ts')).toBe('code');
  });

  it('falls back to the plain page', () => {
    for (const name of ['bin', '.ts', '.bashrc', 'notes.', 'data.unknown']) {
      expect.soft(glyphFor(name), name).toBe('plain');
    }
  });

  it('reads no name from Object.prototype', () => {
    for (const name of ['x.constructor', 'x.__proto__', 'X.Constructor']) {
      expect.soft(glyphFor(name), name).toBe('plain');
    }
  });
});

describe('FileGlyph', () => {
  it('draws the glyph as a hidden outline icon', () => {
    const { container } = render(<FileGlyph name="index.ts" />);
    const svg = container.querySelector('svg');
    expect(svg?.getAttribute('aria-hidden')).toBe('true');
    expect(svg?.getAttribute('class')).toBe('h-4 w-4 shrink-0 text-gray-500 dark:text-gray-400');
    expect(
      Array.from(container.querySelectorAll('path'), (path) => path.getAttribute('d')),
    ).toEqual(['m9 8-4 4 4 4', 'm15 8 4 4-4 4']);
    expect(container.querySelector('circle')).toBeNull();
  });

  it('adds the dot of the information glyph', () => {
    const { container } = render(<FileGlyph name="README.md" />);
    expect(container.querySelectorAll('path')).toHaveLength(2);
    const circle = container.querySelector('circle');
    expect(circle?.getAttribute('cx')).toBe('12');
    expect(circle?.getAttribute('cy')).toBe('8');
    expect(circle?.getAttribute('fill')).toBe('currentColor');
  });
});
