import { readdirSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { read, SRC } from './colorTestSupport';

it('globals.css imports every stylesheet of the design folder once, but for the terminal’s', () => {
  const imports = read('design/globals.css').matchAll(/^@import '\.\/(.+)';$/gm);
  const files = ['tokens', 'styles'].flatMap((folder) =>
    readdirSync(join(SRC, 'design', folder))
      .filter((file) => file.endsWith('.css'))
      .map((file) => `${folder}/${file}`),
  );
  expect(
    Array.from(imports, ([, file]) => file).sort(),
    'A rule in a file that nothing imports has no effect. Import a new file in globals.css, where ' +
      'its rules belong in the order.',
  ).toEqual(files.filter((file) => file !== 'styles/terminal.css').sort());
});
