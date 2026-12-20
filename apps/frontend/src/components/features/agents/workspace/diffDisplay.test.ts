import { describe, expect, it } from 'vitest';

import { toDiffFileDetails } from '../adapt/diff';
import { diffDisplay } from './diffDisplay';

/** The one file a patch names, as the diff views draw it. */
function shown(...patch: string[]) {
  const [file] = toDiffFileDetails(patch.join('\n'));
  return diffDisplay(file);
}

const texts = (display: ReturnType<typeof diffDisplay>) => display.lines.map((line) => line.text);

describe('diffDisplay', () => {
  it('draws a new file from its first hunk, without the headers, and says it was added', () => {
    const display = shown(
      'diff --git a/notes.md b/notes.md',
      'new file mode 100644',
      'index 0000000..3b18e51',
      '--- /dev/null',
      '+++ b/notes.md',
      '@@ -0,0 +1,2 @@',
      '+# Notes',
      '+',
    );
    expect(texts(display)).toEqual(['@@ -0,0 +1,2 @@', '+# Notes', '+']);
    expect(display.facts).toEqual([{ kind: 'added' }]);
  });

  it('says a file was deleted', () => {
    const display = shown(
      'diff --git a/old.txt b/old.txt',
      'deleted file mode 100644',
      'index 3b18e51..0000000',
      '--- a/old.txt',
      '+++ /dev/null',
      '@@ -1 +0,0 @@',
      '-gone',
    );
    expect(texts(display)).toEqual(['@@ -1 +0,0 @@', '-gone']);
    expect(display.facts).toEqual([{ kind: 'deleted' }]);
  });

  it('keeps every line of a hunk, those that look like headers included', () => {
    const display = shown(
      'diff --git a/tick.c b/tick.c',
      'index 15c5242..04c18dc 100644',
      '--- a/tick.c',
      '+++ b/tick.c',
      '@@ -1,3 +1,3 @@',
      ' void tick(void) {',
      '---count;',
      '+++count;',
      ' }',
      '\\ No newline at end of file',
    );
    expect(texts(display)).toEqual([
      '@@ -1,3 +1,3 @@',
      ' void tick(void) {',
      '---count;',
      '+++count;',
      ' }',
      '\\ No newline at end of file',
    ]);
    expect(display.facts).toEqual([]);
  });

  it('names the path a file was renamed from, unquoting it, and has no lines for a pure rename', () => {
    const display = shown(
      'diff --git "a/\\346\\226\\207.md" b/notes.md',
      'similarity index 100%',
      'rename from "\\346\\226\\207.md"',
      'rename to notes.md',
      '',
    );
    expect(display.lines).toEqual([]);
    expect(display.facts).toEqual([{ kind: 'renamed', from: '文.md' }]);
  });

  it('names a copy, and a change of mode with both modes', () => {
    expect(
      shown(
        'diff --git a/a.txt b/b.txt',
        'similarity index 90%',
        'copy from a.txt',
        'copy to b.txt',
        'index 1..2 100644',
        '--- a/a.txt',
        '+++ b/b.txt',
        '@@ -1 +1 @@',
        '-a',
        '+b',
      ).facts,
    ).toEqual([{ kind: 'copied', from: 'a.txt' }]);

    const mode = shown('diff --git a/run.sh b/run.sh', 'old mode 100644', 'new mode 100755');
    expect(mode.lines).toEqual([]);
    expect(mode.facts).toEqual([{ kind: 'modeChanged', from: '100644', to: '100755' }]);
  });

  it('says a binary file is binary, without its Git line', () => {
    const display = shown(
      'diff --git a/logo.png b/logo.png',
      'new file mode 100644',
      'index 0000000..1b2c3d4',
      'Binary files /dev/null and b/logo.png differ',
    );
    expect(display.lines).toEqual([]);
    expect(display.facts).toEqual([{ kind: 'added' }, { kind: 'binary' }]);
  });

  it('draws both halves of a change of type, without the second half’s headers', () => {
    const display = shown(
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
    );
    expect(texts(display)).toEqual([
      '@@ -1 +0,0 @@',
      '-plain text',
      '@@ -0,0 +1 @@',
      '+shared/config.yml',
      '\\ No newline at end of file',
    ]);
    expect(display.facts).toEqual([{ kind: 'typeChanged' }]);
  });

  it('reads a file once', () => {
    const [file] = toDiffFileDetails('diff --git a/x b/x\n@@ -1 +1 @@\n-a\n+b');
    expect(diffDisplay(file)).toBe(diffDisplay(file));
  });
});
