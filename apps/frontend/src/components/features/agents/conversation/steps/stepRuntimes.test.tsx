// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { displayEvents } from '../../adapt/transcriptFold';
import { StepRow } from './StepRow';

// A row and its evidence, from the records each runtime's host stores.

type Payload = Record<string, unknown>;
const DONE: AgentJobApi = { ...RUNNING_JOB, state: 'succeeded', current_attempt_id: 1 };

function show(...calls: { use: Payload; result: Payload }[]) {
  const stored = calls.flatMap(({ use, result }, index) =>
    [
      { event_type: 'tool_use', payload: { id: `c${index}`, ...use } },
      { event_type: 'tool_result', payload: { tool_use_id: `c${index}`, ...result } },
    ].map((event, part) => {
      const id = index * 2 + part + 1;
      return { ...event, id, attempt_id: 1, seq: id, created_at: `2026-12-22T10:00:0${id}Z` };
    }),
  ) as AgentJobEventApi[];
  const row = displayEvents(stored, DONE).flatMap((event, index) =>
    event.kind === 'tool_use' ? [{ event, blockKey: `block:${index}` }] : [],
  );
  expect(row).toHaveLength(calls.length);
  const anchors = row.map(({ blockKey }) => blockKey);
  render(
    <StepRow
      row={{ kind: 'step', key: 'row', anchors, calls: row }}
      openByDefault
      jobId="ajob_1"
    />,
  );
}

const header = () => document.querySelector('button[aria-expanded]')!;
const shown = (name: string) => screen.getByRole('group', { name }).textContent;
const blocks = (text: string) => JSON.stringify([{ type: 'text', text }]);
const LONG = Array.from({ length: 900 }, (_, index) => `line "${index + 1}"`).join('\n');

afterEach(cleanup);

describe('a step of each runtime', () => {
  it('reads a failed command of Claude Code', () => {
    show({
      use: { name: 'Bash', input: { command: 'pytest', description: 'Run the tests' } },
      result: { content: 'Exit code 1\n= 5 failed, 1 passed in 0.40s =', is_error: true },
    });
    expect(header()).toHaveTextContent('Call failedRun the tests5 failed, 1 passed1s');
    expect(shown('Command')).toBe('$ pytest');
    expect(shown('Result')).toBe('= 5 failed, 1 passed in 0.40s =');
    expect(screen.getAllByText('Exit code 1')).toHaveLength(1);
  });

  it('reads merged edits of Claude Code, one of which failed', () => {
    const edit = (old_string: string) => ({
      name: 'Edit',
      input: { file_path: '/w/a.ts', old_string, new_string: 'new' },
    });
    show(
      { use: edit('one'), result: { content: 'Updated.', is_error: false } },
      { use: edit('two'), result: { content: 'Updated.', is_error: false } },
      {
        use: edit('three'),
        result: {
          content: '<tool_use_error>String to replace not found.</tool_use_error>',
          is_error: true,
        },
      },
    );
    expect(header()).toHaveTextContent('Edit a.ts3 edits, 1 failed: String to replace not found.');
    expect(shown('Result')).toBe('String to replace not found.');
    expect(screen.getByRole('button', { name: 'Show the other edit' })).toBeVisible();
  });

  it('reads a command of Codex, whose shell, exit code and output are recorded apart', () => {
    show({
      use: { name: 'commandExecution', input: "/bin/bash -lc 'rg x'" },
      result: { content: 'rg: x: No such file or directory', is_error: true, exit_code: 2 },
    });
    expect(header()).toHaveTextContent('Run rg xrg: x: No such file or directory');
    expect(shown('Command')).toBe('$ rg x');
    expect(screen.getByText('Exit code 2')).toBeVisible();
  });

  it('reads the content blocks of pi, with the exit code at their end said once', () => {
    show({
      use: { name: 'bash', input: { command: 'make' } },
      result: { content: blocks('boom\n\nCommand exited with code 3'), is_error: true },
    });
    expect(header()).toHaveTextContent('Run makeboom');
    expect(shown('Result')).toBe('boom');
    expect(screen.getByText('Exit code 3')).toBeVisible();
    expect(screen.queryByText(/Command exited/)).toBeNull();
  });

  it.each([
    ['in a line', 4000, ''],
    ['in the escape of a character', 4000, '\\u00'],
  ])('reads what is left of pi’s blocks when the cut falls %s', (_, size, end) => {
    const content = blocks(LONG).slice(0, size - end.length) + end;
    show({ use: { name: 'bash', input: { command: 'cat log' } }, result: { content } });
    expect(header()).toHaveTextContent(/Run cat log1s$/);
    expect(shown('Result')).toBe(LONG.split('\n').slice(0, 10).join('\n'));
    expect(screen.getByRole('note')).toHaveTextContent('The stored output was cut short.');
    expect(screen.queryByRole('button', { name: /earlier/ })).toBeNull();
  });

  it('reads a call of an ACP agent by its title and kind', () => {
    show({
      use: { name: 'Run the tests', kind: 'execute', input: { command: 'pytest -q' } },
      result: { content: LONG.slice(0, 4000), is_error: false },
    });
    expect(header()).toHaveTextContent(/^Run the tests1s$/);
    expect(shown('Command')).toBe('$ pytest -q');
    expect(screen.getByRole('note')).toBeVisible();
  });

  it('reads a file as OpenCode returns it', () => {
    show({
      use: { name: 'read', input: { filePath: '/w/a.ts', offset: 5, limit: 2 } },
      result: { content: '<file>\n00005| a\n00006| b\n</file>', is_error: false },
    });
    expect(header()).toHaveTextContent('Read a.ts2 lines');
    expect(screen.getByText('lines 5–6')).toBeVisible();
  });
});
