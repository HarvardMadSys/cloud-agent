import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Muted text is `text-muted`, which reads at WCAG AA on both grounds: 5.3:1
 * on white and 6.9:1 on the dark surface. The pair it replaced,
 * `text-gray-400` with `dark:text-gray-500`, measured 2.5:1 and 3.7:1, under
 * AA's 4.5:1 in both themes, and in light mode under the 3:1 an icon needs.
 * Nothing about writing the pair warns you, so this walks the source for it.
 */

const SRC = resolve(__dirname, '..');
const BASE = /(?:^|[\s'"`])text-gray-400(?=[\s'"`]|$)/;
const DARK = /(?:^|[\s'"`])dark:text-gray-500(?=[\s'"`]|$)/;

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

describe('muted text contrast', () => {
  it('uses text-muted, not text-gray-400 with dark:text-gray-500', () => {
    const offenders = sources(SRC).flatMap((path) =>
      readFileSync(path, 'utf8')
        .split('\n')
        .flatMap((line, index) =>
          BASE.test(line) && DARK.test(line) ? [`${relative(SRC, path)}:${index + 1}`] : [],
        ),
    );
    expect(offenders).toEqual([]);
  });
});
