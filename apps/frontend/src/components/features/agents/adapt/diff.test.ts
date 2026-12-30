import { describe, expect, it } from 'vitest';

import { toDiffFileDetails } from './diff';

describe('patch parsing', () => {
  const PATCH = [
    'diff --git a/src/x.py b/src/x.py',
    'index 111..222 100644',
    '--- a/src/x.py',
    '+++ b/src/x.py',
    '@@ -1,3 +1,3 @@',
    ' context',
    '-old',
    '+new',
  ].join('\n');

  // `文档.md` as `git diff` writes it: quoted, each byte of its UTF-8 spelling an octal escape.
  const QUOTED = [
    'diff --git "a/\\346\\226\\207\\346\\241\\243.md" "b/\\346\\226\\207\\346\\241\\243.md"',
    'index ce01362..3b18e51 100644',
    '--- "a/\\346\\226\\207\\346\\241\\243.md"',
    '+++ "b/\\346\\226\\207\\346\\241\\243.md"',
    '@@ -1 +1 @@',
    '-hello',
    '+hello world',
  ].join('\n');

  it('keeps a quoted file out of the file listed before it', () => {
    const patch = `${PATCH}\n${QUOTED}`;
    expect(toDiffFileDetails(patch)).toEqual([
      expect.objectContaining({ path: 'src/x.py', add: 1, del: 1 }),
      expect.objectContaining({ path: '文档.md', add: 1, del: 1 }),
    ]);
  });

  it.each([
    ['tab\\tname.md', 'tab\tname.md'],
    ['say \\"hi\\".md', 'say "hi".md'],
    ['back\\\\slash.md', 'back\\slash.md'],
  ])('decodes the escape in "b/%s"', (quoted, path) => {
    expect(toDiffFileDetails(`diff --git "a/${quoted}" "b/${quoted}"`)).toMatchObject([{ path }]);
  });

  it('leaves out a file whose name is not UTF-8, with its lines', () => {
    // A Latin-1 `café.md`: \351 spells no UTF-8 name, and the workspace lists no such file to
    // open.
    const latin1 = [
      'diff --git "a/caf\\351.md" "b/caf\\351.md"',
      'index ce01362..3b18e51 100644',
      '--- "a/caf\\351.md"',
      '+++ "b/caf\\351.md"',
      '@@ -1 +1 @@',
      '-hello',
      '+hello world',
    ].join('\n');
    const patch = `${PATCH}\n${latin1}`;
    expect(toDiffFileDetails(patch)).toEqual([
      expect.objectContaining({ path: 'src/x.py', add: 1, del: 1 }),
    ]);
  });

  it('reads a header that quotes only one of its names', () => {
    const rename = [
      'diff --git a/plain.md "b/\\345\\220\\215\\345\\255\\227.md"',
      'similarity index 100%',
      'rename from plain.md',
      'rename to "\\345\\220\\215\\345\\255\\227.md"',
    ].join('\n');
    expect(toDiffFileDetails(rename)).toMatchObject([{ path: '名字.md' }]);
  });

  it('reads each line of a hunk by its first character', () => {
    const patch = [
      'diff --git a/tick.c b/tick.c',
      'index 15c5242..04c18dc 100644',
      '--- a/tick.c',
      '+++ b/tick.c',
      '@@ -1,3 +1,3 @@',
      ' void tick(void) {',
      '---count;',
      '+++count;',
      ' }',
    ].join('\n');
    const [file] = toDiffFileDetails(patch);
    expect(file).toMatchObject({ add: 1, del: 1 });
    expect(file.lines.slice(0, 2)).toEqual([
      { marker: 'ctx', text: '--- a/tick.c' },
      { marker: 'ctx', text: '+++ b/tick.c' },
    ]);
    expect(file.lines.slice(4, 6)).toEqual([
      { marker: 'del', text: '---count;' },
      { marker: 'add', text: '+++count;' },
    ]);
  });

  it('reads a file that became a symlink as one changed file', () => {
    // `git diff` writes a change of file type as a deletion and a creation under one name.
    const patch = [
      'diff --git a/config.yml b/config.yml',
      'deleted file mode 100644',
      'index a52e282..0000000',
      '--- a/config.yml',
      '+++ /dev/null',
      '@@ -1 +0,0 @@',
      '-plain text',
      'diff --git a/config.yml b/config.yml',
      'new file mode 120000',
      'index 0000000..0190743',
      '--- /dev/null',
      '+++ b/config.yml',
      '@@ -0,0 +1 @@',
      '+shared/config.yml',
      '\\ No newline at end of file',
    ].join('\n');
    const files = toDiffFileDetails(patch);
    expect(files).toEqual([expect.objectContaining({ path: 'config.yml', add: 1, del: 1 })]);
    expect(files[0].lines.filter((line) => line.marker !== 'ctx')).toEqual([
      { marker: 'hunk', text: '@@ -1 +0,0 @@' },
      { marker: 'del', text: '-plain text' },
      { marker: 'hunk', text: '@@ -0,0 +1 @@' },
      { marker: 'add', text: '+shared/config.yml' },
    ]);
  });
});
