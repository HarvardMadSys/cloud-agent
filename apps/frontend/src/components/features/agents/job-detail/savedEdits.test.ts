import { describe, expect, it } from 'vitest';

import type { AgentEvent, ToolUseEvent } from '../types';
import { fileNames, savedEdits } from './savedEdits';

function edit(path: string, extra: Partial<ToolUseEvent> = {}): AgentEvent {
  return {
    kind: 'tool_use',
    tool: 'Edit',
    detail: path,
    input: { file_path: path, old_string: 'a', new_string: 'b' },
    resultState: 'received',
    ...extra,
  };
}

const write = (path: string) => edit(path, { tool: 'Write', input: { path, content: 'x' } });

describe('the edits a run saved', () => {
  it('counts each edit and write that succeeded, and each file once', () => {
    expect(
      savedEdits([
        write('/workspace/src/b.ts'),
        edit('/workspace/src/a.ts'),
        { kind: 'message', text: 'Now the other file.' },
        edit('src/b.ts'),
      ]),
    ).toEqual({ count: 3, paths: ['src/b.ts', 'src/a.ts'] });
  });

  it('counts a subagent’s edits', () => {
    expect(savedEdits([edit('a.ts', { parentToolUseId: 'toolu_agent' })]).count).toBe(1);
  });

  it('leaves out an edit with any other result', () => {
    for (const resultState of [
      'failed',
      'skipped',
      'waiting',
      'not_recorded',
      'cancelled',
      'unknown',
    ] as const) {
      expect
        .soft(savedEdits([edit('a.ts', { resultState })]), resultState)
        .toEqual({ count: 0, paths: [] });
    }
  });

  it('leaves out an error, a read, a command, and an MCP server’s own edit tool', () => {
    expect(
      savedEdits([
        edit('a.ts', { outputIsError: true }),
        edit('a.ts', { tool: 'Read', input: { file_path: 'a.ts' } }),
        edit('a.ts', { tool: 'Bash', input: { command: 'sed -i s/a/b/ a.ts' } }),
        edit('a.ts', { mcpServer: 'files' }),
      ]).count,
    ).toBe(0);
  });

  it('leaves out paths outside the workspace', () => {
    for (const path of [
      '/tmp/probe.py',
      '/home/agent/.claude/plans/p.md',
      '/workspace',
      '/workspace-old/a.ts',
      '/workspace/../etc/hosts',
      '../a.ts',
      'src/../../a.ts',
    ]) {
      expect.soft(savedEdits([edit(path), write(path)]), path).toEqual({ count: 0, paths: [] });
    }
  });

  it('reads every spelling of a path in the workspace as one file', () => {
    expect(
      savedEdits(
        ['src/a.ts', './src/a.ts', '/workspace/src/a.ts', '/workspace/lib/../src//a.ts'].map(
          (path) => edit(path),
        ),
      ),
    ).toEqual({ count: 4, paths: ['src/a.ts'] });
  });

  it('names files, and gives the paths of two that share a name', () => {
    expect(fileNames(['src/index.ts', 'lib/index.ts', 'src/app.ts'])).toEqual([
      'src/index.ts',
      'lib/index.ts',
      'app.ts',
    ]);
  });
});
