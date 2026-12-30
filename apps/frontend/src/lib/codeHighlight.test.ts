import { describe, expect, it } from 'vitest';

import { highlightCode, highlightFence, type CodeToken } from './codeHighlight';

const text = (tokens: CodeToken[]): string => tokens.map((token) => token.text).join('');
const kinds = (tokens: CodeToken[], kind: CodeToken['kind']): string[] =>
  tokens.filter((token) => token.kind === kind).map((token) => token.text);

describe('highlightCode', () => {
  it('keeps every character of the source, line for line', () => {
    const source = 'const a = 1;\n\nif (a) {\n  return "x";\n}\n';
    const lines = highlightCode(source, 'app.ts');

    expect(lines.map(text).join('\n')).toBe(source);
  });

  it('classifies keywords, strings, numbers and comments', () => {
    const [line] = highlightCode('const total = 42; // sum', 'sum.ts');

    expect(kinds(line, 'keyword')).toEqual(['const']);
    expect(kinds(line, 'number')).toEqual(['42']);
    expect(kinds(line, 'comment')).toEqual(['// sum']);
  });

  it('carries multi-line strings and comments across line boundaries', () => {
    const lines = highlightCode('"""\ndoc\n"""\nx = 1\n', 'mod.py');

    expect(lines[0][0].kind).toBe('string');
    expect(lines[1][0]).toEqual({ text: 'doc', kind: 'string' });
    expect(kinds(lines[3], 'number')).toEqual(['1']);
  });

  it('does not run a single-quoted string past the end of its line', () => {
    const lines = highlightCode("label = 'unterminated\nkeep = 2\n", 'conf.py');

    expect(kinds(lines[0], 'string')).toEqual(["'unterminated"]);
    expect(kinds(lines[1], 'number')).toEqual(['2']);
  });

  it('colours markup tags and attributes', () => {
    const [line] = highlightCode('<p align="center">Hi</p>', 'README.md');

    expect(kinds(line, 'tag')).toEqual(['<p', '>', '</p', '>']);
    expect(kinds(line, 'attr')).toEqual(['align']);
    expect(kinds(line, 'string')).toEqual(['"center"']);
  });

  it.each([
    ['README.md', "Don't edit this file, it is generated.", []],
    ['index.html', '<p title="it\'s">Don\'t</p>', ['"it\'s"']],
    [
      'lib.rs',
      "fn f<'a>(x: &'a str, c: char) -> &'static str { g('b', '\\n', \"d\") }",
      ["'b'", "'\\n'", '"d"'],
    ],
    ['conf.yaml', 'note: it\'s the café\'s "best"', ['"best"']],
    ['conf.yaml', 'names: [\'a\', "b"]', ["'a'", '"b"']],
    ['.env', 'NAME="value"', ['"value"']],
    ['index.php', "echo 'two words';", ["'two words'"]],
  ])('reads as strings only what is quoted in %s: %s', (path, source, strings) => {
    const [line] = highlightCode(source, path);
    expect(kinds(line, 'string')).toEqual(strings);
    expect(text(line)).toBe(source);
  });

  it.each([
    ['conf.yaml', "note: it's here # why", ['# why']],
    ['site.css', 'a { background: url(http://x/y.png); color: red }', []],
    ['site.css', 'a { background: url(//x/y.png) } /* why */', ['/* why */']],
    ['site.scss', 'a { b: url("//x") } // why', ['// why']],
  ])('finds the comments of %s: %s', (path, source, comments) => {
    const [line] = highlightCode(source, path);
    expect(kinds(line, 'comment')).toEqual(comments);
  });

  it('matches SQL keywords regardless of case and leaves unknown types plain', () => {
    const [sql] = highlightCode('SELECT id FROM users', 'query.sql');
    const [unknown] = highlightCode('SELECT id FROM users', 'notes.unknownext');

    expect(kinds(sql, 'keyword')).toEqual(['SELECT', 'FROM']);
    expect(unknown).toEqual([{ text: 'SELECT id FROM users', kind: 'plain' }]);
  });

  it('recognises extensionless well-known filenames', () => {
    const [line] = highlightCode('# base image\nFROM x', 'ops/Dockerfile');

    expect(kinds(line, 'comment')).toEqual(['# base image']);
  });

  it('reads no file name off Object.prototype', () => {
    for (const path of ['constructor', 'src/__proto__', 'lib/x.constructor', 'x.__proto__']) {
      expect.soft(highlightCode('a', path), path).toEqual([[{ text: 'a', kind: 'plain' }]]);
    }
  });
});

describe('highlightFence', () => {
  it('resolves the names fences use, not only file extensions', () => {
    const kinds = (lines: CodeToken[][]) => lines.flat().map((token) => token.kind);
    expect(kinds(highlightFence('def f(): pass', 'python'))).toContain('keyword');
    expect(kinds(highlightFence('def f(): pass', 'py'))).toContain('keyword');
    expect(kinds(highlightFence('SELECT 1', 'PostgreSQL'))).toContain('keyword');
    expect(kinds(highlightFence('export FOO=1', 'console'))).toContain('keyword');
  });

  it('leaves an unknown language plain, line by line', () => {
    expect(highlightFence('a\nb', 'brainfuck')).toEqual([
      [{ text: 'a', kind: 'plain' }],
      [{ text: 'b', kind: 'plain' }],
    ]);
  });

  it('reads no fence label off Object.prototype', () => {
    for (const language of ['constructor', 'Constructor', '__proto__']) {
      expect
        .soft(highlightFence('a\nb', language), language)
        .toEqual([[{ text: 'a', kind: 'plain' }], [{ text: 'b', kind: 'plain' }]]);
    }
  });
});
