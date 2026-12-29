import { describe, expect, it } from 'vitest';

import { translate, type Translator } from '@/lib/i18n/translate';
import edits from '../../../../../../../tests/fixtures/edit_line_counts.json';
import {
  changeDiff,
  lastLines,
  lineDiff,
  readToolCall,
  recordedExitCode,
  recordedStderr,
  toolCallRowText,
  type ToolCallReading,
  withoutExitLine,
} from './toolCallReading';

const t: Translator = (key, vars) => translate('en', key, vars);

function change(reading: ToolCallReading | null) {
  if (reading?.kind !== 'change') throw new Error(`Not a change: ${JSON.stringify(reading)}`);
  return reading;
}

describe('commands', () => {
  it('reads each CLI shell call as its command and description', () => {
    expect(
      readToolCall({
        tool: 'Bash',
        input: { command: 'npm test', description: 'Run the unit tests', timeout: 120000 },
      }),
    ).toEqual({ kind: 'command', command: 'npm test', description: 'Run the unit tests' });
    // Codex records a command item's command line as the input itself.
    expect(readToolCall({ tool: 'commandExecution', input: "bash -lc 'cargo build'" })).toEqual({
      kind: 'command',
      command: "bash -lc 'cargo build'",
    });
    // OpenCode and Kilo, pi, and the older Codex tools.
    expect(readToolCall({ tool: 'bash', input: { command: 'ls', description: 'List' } })).toEqual({
      kind: 'command',
      command: 'ls',
      description: 'List',
    });
    expect(readToolCall({ tool: 'shell', input: { command: ['bash', '-lc', 'ls'] } })).toEqual({
      kind: 'command',
      command: 'bash -lc ls',
    });
    // The transcript names a Codex command Shell; its input is still the command line.
    expect(readToolCall({ tool: 'Shell', input: '/bin/bash -lc "pytest -q"' })).toEqual({
      kind: 'command',
      command: '/bin/bash -lc "pytest -q"',
    });
    expect(
      readToolCall({ tool: 'functions.exec_command', input: JSON.stringify({ cmd: 'rg x' }) }),
    ).toEqual({ kind: 'command', command: 'rg x' });
  });

  it('writes an argument vector as a command line that runs the same words', () => {
    const argv = (command: string[]) => readToolCall({ tool: 'shell', input: { command } });
    expect(argv(['bash', '-lc', 'echo a b'])).toEqual({
      kind: 'command',
      command: "bash -lc 'echo a b'",
    });
    expect(argv(['git', 'commit', '-m', "it's done"])).toEqual({
      kind: 'command',
      command: "git commit -m 'it'\\''s done'",
    });
    expect(argv(['ls', '', 'a|b', '$HOME', 'src/app.ts', '--max=2'])).toEqual({
      kind: 'command',
      command: "ls '' 'a|b' '$HOME' src/app.ts --max=2",
    });
  });

  it('reads an ACP call by the kind its agent recorded, not by its title', () => {
    expect(
      readToolCall({ tool: 'Run pytest', input: { command: 'pytest -q' }, nativeKind: 'execute' }),
    ).toEqual({ kind: 'command', command: 'pytest -q' });
    expect(readToolCall({ tool: 'Run pytest', input: { command: 'pytest -q' } })).toBeNull();
  });

  it('reads nothing from an ACP call’s title, whatever it ends with', () => {
    // A title that ends like a tool's name is still a title: the kind decides.
    const input = { command: 'npm run build', path: 'package.json' };
    expect(readToolCall({ tool: 'Run npm run build.read', input, nativeKind: 'execute' })).toEqual({
      kind: 'command',
      command: 'npm run build',
    });
    expect(readToolCall({ tool: 'Bash', input, nativeKind: 'other' })).toBeNull();
    // Nor a line range, which only a read tool's own name promises.
    expect(
      readToolCall({ tool: 'read', input: { path: 'a.ts', offset: 5 }, nativeKind: 'read' }),
    ).toEqual({ kind: 'read', path: 'a.ts' });
  });

  it('reads nothing from a call it does not know, or from a server’s tool', () => {
    expect(readToolCall({ tool: 'Mystery', input: { command: 'rm -rf /' } })).toBeNull();
    expect(readToolCall({ tool: 'mcp__shell__bash', input: { command: 'ls' } })).toBeNull();
    expect(readToolCall({ tool: 'bash', input: { command: 'ls' }, mcpServer: 'tools' })).toBeNull();
    expect(readToolCall({ tool: 'Bash', input: { description: 'No command' } })).toBeNull();
    expect(readToolCall({ tool: 'Bash', input: undefined })).toBeNull();
  });
});

describe('reads', () => {
  it('reads the file and the lines from 1 that offset and limit ask for', () => {
    expect(readToolCall({ tool: 'Read', input: { file_path: 'src/app.ts' } })).toEqual({
      kind: 'read',
      path: 'src/app.ts',
    });
    expect(
      readToolCall({ tool: 'Read', input: { file_path: 'a.ts', offset: 10, limit: 20 } }),
    ).toEqual({ kind: 'read', path: 'a.ts', lines: { start: 10, end: 29 } });
    // OpenCode and Kilo name it filePath, pi path; offset 0 reads from the start.
    expect(
      readToolCall({ tool: 'read', input: { filePath: 'a.ts', offset: 0, limit: 5 } }),
    ).toEqual({ kind: 'read', path: 'a.ts', lines: { start: 1, end: 5 } });
    expect(readToolCall({ tool: 'read', input: { path: 'a.ts', offset: 40 } })).toEqual({
      kind: 'read',
      path: 'a.ts',
      lines: { start: 40 },
    });
  });

  it('names no lines for a read tool whose offset it does not know', () => {
    expect(
      readToolCall({ tool: 'read_file', input: { path: 'a.ts', offset: 10, limit: 5 } }),
    ).toEqual({ kind: 'read', path: 'a.ts' });
  });
});

describe('changes', () => {
  it('reads an edit, a multi-edit and pi’s edits as replacements', () => {
    expect(
      change(
        readToolCall({
          tool: 'Edit',
          input: { file_path: 'a.ts', old_string: 'x', new_string: 'y', replace_all: true },
        }),
      ),
    ).toMatchObject({ path: 'a.ts', edits: [{ before: 'x', after: 'y' }], write: false });
    expect(
      change(
        readToolCall({
          tool: 'MultiEdit',
          input: {
            file_path: 'a.ts',
            edits: [
              { old_string: 'a', new_string: 'b' },
              { old_string: 'c', new_string: '' },
            ],
          },
        }),
      ).edits,
    ).toEqual([
      { before: 'a', after: 'b' },
      { before: 'c', after: '' },
    ]);
    expect(
      change(
        readToolCall({ tool: 'edit', input: { filePath: 'a.ts', oldString: 'a', newString: 'b' } }),
      ).edits,
    ).toEqual([{ before: 'a', after: 'b' }]);
    expect(
      change(
        readToolCall({
          tool: 'edit',
          input: { path: 'a.ts', edits: [{ oldText: 'a', newText: 'b' }] },
        }),
      ).edits,
    ).toEqual([{ before: 'a', after: 'b' }]);
  });

  it('reads a write as its content added, with no removed lines claimed', () => {
    const write = change(
      readToolCall({ tool: 'Write', input: { file_path: 'n.md', content: 'a\nb\n' } }),
    );
    expect(write).toMatchObject({ path: 'n.md', write: true });
    expect(changeDiff(write)).toMatchObject({ added: 2, removed: 0 });
    expect(toolCallRowText(t, write)).toBe('n.md +2');
    expect(readToolCall({ tool: 'Write', input: { file_path: 'n.md' } })).toBeNull();
  });

  it('counts and draws an edit as the lines it changes, keeping the ones it repeats', () => {
    const edit = change(
      readToolCall({
        tool: 'Edit',
        input: {
          file_path: 'a.ts',
          old_string: 'one\ntwo\nthree',
          new_string: 'one\n2\nthree\nfour',
        },
      }),
    );
    expect(changeDiff(edit)).toEqual({
      lines: [
        { marker: 'ctx', text: 'one' },
        { marker: 'del', text: 'two' },
        { marker: 'add', text: '2' },
        { marker: 'ctx', text: 'three' },
        { marker: 'add', text: 'four' },
      ],
      added: 2,
      removed: 1,
    });
    expect(toolCallRowText(t, edit)).toBe('a.ts +2 −1');
  });

  it('separates the edits of one call, and reads a call once', () => {
    const input = {
      file_path: 'a.ts',
      edits: [
        { old_string: 'a', new_string: 'b' },
        { old_string: 'c', new_string: 'd' },
      ],
    };
    const first = change(readToolCall({ tool: 'MultiEdit', input }));
    expect(changeDiff(first).lines.map((line) => line.marker)).toEqual([
      'del',
      'add',
      'hunk',
      'del',
      'add',
    ]);
    expect(readToolCall({ tool: 'MultiEdit', input })).toBe(first);
  });

  it('reads a call whose arguments are text once, by the call', () => {
    const call = {
      tool: 'Write',
      input: JSON.stringify({ file_path: 'a.ts', content: 'one\ntwo\n' }),
    };
    const first = change(readToolCall(call));
    expect(changeDiff(first).added).toBe(2);
    expect(readToolCall(call)).toBe(first);
    // The same call with other arguments is read again.
    const edited = { ...call, input: JSON.stringify({ file_path: 'b.ts', content: 'x' }) };
    expect(change(readToolCall(edited)).path).toBe('b.ts');
  });

  it.each(edits.cases)('counts the lines of an edit as Files does: $name', (edit) => {
    const reading = change(
      readToolCall({
        tool: 'Edit',
        input: { file_path: 'a.ts', old_string: edit.old, new_string: edit.new },
      }),
    );
    expect(changeDiff(reading)).toMatchObject({ added: edit.added, removed: edit.removed });
  });

  it('draws a very large edit as removed then added, without matching', () => {
    const old = Array.from({ length: 600 }, (_, n) => `old ${n}`).join('\n');
    const next = Array.from({ length: 600 }, (_, n) => `new ${n}`).join('\n');
    const lines = lineDiff(old, next);
    expect(lines).toHaveLength(1200);
    expect(lines[0].marker).toBe('del');
    expect(lines[600].marker).toBe('add');
  });
});

describe('what a command’s result states', () => {
  it('takes the runtime’s exit code, or the one Claude Code writes in a failed result', () => {
    expect(recordedExitCode(2, 'out', true)).toBe(2);
    expect(recordedExitCode(0, undefined, false)).toBe(0);
    expect(recordedExitCode(undefined, 'Exit code 127\nsh: x: not found', true)).toBe(127);
    expect(recordedExitCode(null, 'Exit code 1', true)).toBe(1);
    // A successful result states none, and text that only mentions one is not one.
    expect(recordedExitCode(undefined, 'Exit code 1\n', false)).toBeNull();
    expect(recordedExitCode(undefined, 'The Exit code 1 was', true)).toBeNull();
  });

  it('drops the exit code line a failed Claude Code result starts with, and only that', () => {
    expect(withoutExitLine('Exit code 1\nboom\n', true)).toBe('boom\n');
    expect(withoutExitLine('Exit code 1', true)).toBe('');
    expect(withoutExitLine('Exit code 1\nok', false)).toBe('Exit code 1\nok');
    expect(withoutExitLine('boom\nExit code 1', true)).toBe('boom\nExit code 1');
  });

  it('keeps stderr only when the runtime recorded it apart and it holds text', () => {
    expect(recordedStderr({ stdout: 'a', stderr: 'warning: x\n' })).toBe('warning: x\n');
    expect(recordedStderr({ stdout: 'a', stderr: '  ' })).toBeUndefined();
    expect(recordedStderr('Error: Exit code 1')).toBeUndefined();
  });

  it('reads the last lines of an output and how many it has', () => {
    expect(lastLines('a\nb\nc\nd\n\n', 2)).toEqual({ lines: ['c', 'd'], total: 4 });
    expect(lastLines('only', 12)).toEqual({ lines: ['only'], total: 1 });
  });

  it('reads a long run of spaces inside the text in one pass', () => {
    const text = `a${' '.repeat(100_000)}b`;
    const started = performance.now();
    expect(lastLines(`${text} \n`, 1)).toEqual({ lines: [text], total: 1 });
    expect(performance.now() - started).toBeLessThan(500);
  });
});

describe('row text', () => {
  it('says what the row shows', () => {
    expect(
      toolCallRowText(t, { kind: 'command', command: 'npm test', description: 'Run the tests' }),
    ).toBe('Run the tests $ npm test');
    expect(toolCallRowText(t, { kind: 'command', command: 'ls' })).toBe('$ ls');
    expect(toolCallRowText(t, { kind: 'read', path: 'a.ts', lines: { start: 3, end: 9 } })).toBe(
      'a.ts lines 3–9',
    );
    expect(toolCallRowText(t, { kind: 'read', path: 'a.ts', lines: { start: 3 } })).toBe(
      'a.ts from line 3',
    );
  });
});
