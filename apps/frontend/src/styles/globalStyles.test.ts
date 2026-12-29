import { readdirSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { read, SRC } from './colorTestSupport';

it('globals.css imports every stylesheet of its folder once, but for the terminal’s', () => {
  const imports = read('styles/globals.css').matchAll(/^@import '\.\/(.+)';$/gm);
  const files = readdirSync(join(SRC, 'styles')).filter((file) => file.endsWith('.css'));
  expect(
    Array.from(imports, ([, file]) => file).sort(),
    'A rule in a file that nothing imports has no effect. Import a new file in globals.css, where ' +
      'its rules belong in the order.',
  ).toEqual(files.filter((file) => file !== 'globals.css' && file !== 'terminal.css').sort());
});
