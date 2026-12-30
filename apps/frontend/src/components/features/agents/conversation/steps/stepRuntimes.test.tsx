// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { attemptLog, call } from '@/test/trajectories';
import { turnRows } from '../../adapt/turnRows';
import { StepRow } from './StepRow';

// A row and its evidence, from what each runtime tells of a call.

function show(...calls: ReturnType<typeof call>[]) {
  const spans = calls.map((one) => ({ duration_ms: 1000, ...one }));
  const row = turnRows([attemptLog(spans)]).flatMap((event, index) =>
    event.kind === 'tool_use' ? [{ event, blockKey: `block:${index}` }] : [],
  );
  const anchors = row.map(({ blockKey }) => blockKey);
  render(<StepRow row={{ kind: 'step', key: 'row', anchors, calls: row }} openByDefault />);
}

const header = () => document.querySelector('button[aria-expanded]')!;
const shown = (name: string) => screen.getByRole('group', { name }).textContent;
const blocks = (text: string) => JSON.stringify([{ type: 'text', text }]);
const LONG = Array.from({ length: 900 }, (_, index) => `line "${index + 1}"`).join('\n');

afterEach(cleanup);

describe('a step of each runtime', () => {
  it('reads a failed command of Claude Code', () => {
    const input = { command: 'pytest', description: 'Run the tests' };
    const output = 'Exit code 1\n= 5 failed, 1 passed in 0.40s =';
    show(call('Bash', input, output, { state: 'failed' }));
    expect(header()).toHaveTextContent('Call failedRun the tests5 failed, 1 passed1s');
    expect(shown('Command')).toBe('$ pytest');
    expect(shown('Result')).toBe('= 5 failed, 1 passed in 0.40s =');
    expect(screen.getAllByText('Exit code 1')).toHaveLength(1);
  });

  it('reads merged edits of Claude Code, one of which failed', () => {
    const edit = (old_string: string) => ({ file_path: '/w/a.ts', old_string, new_string: 'new' });
    const refusal = '<tool_use_error>String to replace not found.</tool_use_error>';
    show(
      call('Edit', edit('one'), 'Updated.'),
      call('Edit', edit('two'), 'Updated.'),
      call('Edit', edit('three'), refusal, { state: 'failed' }),
    );
    expect(header()).toHaveTextContent('Edit a.ts3 edits, 1 failed: String to replace not found.');
    expect(shown('Result')).toBe('String to replace not found.');
    expect(screen.getByRole('button', { name: 'Show the other edit' })).toBeVisible();
  });

  it('reads a command of Codex, whose shell, exit code and output are recorded apart', () => {
    show(
      call('commandExecution', "/bin/bash -lc 'rg x'", 'rg: x: No such file or directory', {
        state: 'failed',
        facts: { exit_code: 2 },
      }),
    );
    expect(header()).toHaveTextContent('Run rg xrg: x: No such file or directory');
    expect(shown('Command')).toBe('$ rg x');
    expect(screen.getByText('Exit code 2')).toBeVisible();
  });

  it('reads the content blocks of pi, with the exit code at their end said once', () => {
    const output = blocks('boom\n\nCommand exited with code 3');
    show(call('bash', { command: 'make' }, output, { state: 'failed' }));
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
    show(call('bash', { command: 'cat log' }, content));
    expect(header()).toHaveTextContent(/Run cat log1s$/);
    expect(shown('Result')).toBe(LONG.split('\n').slice(0, 10).join('\n'));
    expect(screen.getByRole('note')).toHaveTextContent('The stored output was cut short.');
    expect(screen.queryByRole('button', { name: /earlier/ })).toBeNull();
  });

  it('reads a call of an ACP agent by its title and kind', () => {
    const data = { kind: 'execute' };
    show(call('Run the tests', { command: 'pytest -q' }, LONG.slice(0, 4000), { data }));
    expect(header()).toHaveTextContent(/^Run the tests1s$/);
    expect(shown('Command')).toBe('$ pytest -q');
    expect(screen.getByRole('note')).toBeVisible();
  });

  it('reads a file as OpenCode returns it', () => {
    const input = { filePath: '/w/a.ts', offset: 5, limit: 2 };
    show(call('read', input, '<file>\n00005| a\n00006| b\n</file>'));
    expect(header()).toHaveTextContent('Read a.ts2 lines');
    expect(screen.getByText('lines 5–6')).toBeVisible();
  });
});
