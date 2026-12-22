import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

// The app writes every number without an approximation or a lower-bound sign.
// What is estimated, and what a total leaves out, is said in words, in a label
// or a note.

const SRC = resolve(__dirname, '..');
/** U+2248 and U+2265, as themselves or as a JavaScript, CSS or HTML escape. */
const SIGN =
  /[\u2248\u2265]|\\(?:u|u\{0*|0{0,2})(?:2248|2265)|&(?:asymp|ap|approx|thkap|thickapprox|ge|geq);|&#(?:0*(?:8776|8805)|x0*(?:2248|2265));/i;

function sources(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return entry.name === '__tests__' ? [] : sources(path);
    return /\.(?:tsx?|css)$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [path] : [];
  });
}

describe('the approximation and lower-bound signs', () => {
  it.each([
    ['\u2248', '\\u2248', '\\u{2248}', '\\2248', '&asymp;', '&#8776;', '&#x2248;'],
    ['\u2265', '\\u2265', '\\u{2265}', '\\2265', '&ge;', '&#8805;', '&#x2265;'],
  ])('recognizes %s as a character and as an escape', (...written) => {
    expect(written.filter((text) => !SIGN.test(text))).toEqual([]);
  });

  it('are in no source file', () => {
    const files = sources(SRC);
    expect(files.length).toBeGreaterThan(100);
    const found = files.filter((path) => SIGN.test(readFileSync(path, 'utf8')));
    expect(found.map((path) => relative(SRC, path))).toEqual([]);
  });
});
