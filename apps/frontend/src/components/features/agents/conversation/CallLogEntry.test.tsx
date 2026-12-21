// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { RUNNING_JOB } from '@/test/agentJobs';
import { toDisplayJob } from '../adapt/jobAdapter';
import type { AgentEvent } from '../types';
import { RESULT_PREVIEW_LINES } from './CallLogEntry';
import { EventList, EventRow } from './ChatMessages';

// Detailed lists a run's calls as a log: a dot for how each ended, the tool and
// what it ran on, then its input and the first lines of its result. A command
// shows `$ command` and the last lines of its result, a change its diff, and a
// read its file and lines.

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

const jobId = 'ajob_1';
const renderEvent = (event: AgentEvent, _index: number, blockKey: string) => (
  <EventRow event={event} blockKey={blockKey} />
);

function call(sourceEventId: number, change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Bash',
    detail: 'npm test',
    input: { command: 'npm test' },
    output: ['ok'],
    resultState: 'received',
    sourceEventId,
    ...change,
  };
}

function entries(events: AgentEvent[]): HTMLElement[] {
  render(<EventList {...{ events, jobId, renderEvent }} presentation="detailed" />);
  const hide = screen.getByRole('button', { name: /^Hide tool calls?$/ });
  const log = document.getElementById(hide.getAttribute('aria-controls')!)!;
  return Array.from(log.querySelectorAll('section'));
}

afterEach(cleanup);

describe('the call log of Detailed', () => {
  it('names each call with what it ran on, its input and its result', () => {
    const grep = { tool: 'Grep', detail: 'TODO', input: { pattern: 'TODO', path: 'src' } };
    const [entry] = entries([call(1, grep)]);
    expect(entry).toHaveTextContent(/^Grep · Call 1\(TODO in src\)/);
    const [input, result] = entry.querySelectorAll('pre');
    expect(input).toHaveTextContent('"pattern": "TODO"');
    expect(result).toHaveTextContent('ok');
  });

  it('shows the first lines of a long result and opens to the rest', () => {
    const lines = Array.from({ length: RESULT_PREVIEW_LINES + 5 }, (_, n) => `line ${n + 1}`);
    const grep = { tool: 'Grep', detail: 'line', input: { pattern: 'line' } };
    const [entry] = entries([call(1, { ...grep, output: lines })]);
    const result = entry.querySelectorAll('pre')[1];
    expect(result.textContent).toBe(lines.slice(0, RESULT_PREVIEW_LINES).join('\n'));

    const more = screen.getByRole('button', { name: '… +5 lines' });
    expect(more).toHaveAttribute('aria-expanded', 'false');
    expect(more).toHaveAttribute('aria-controls', result.id);
    fireEvent.click(more);
    expect(result.textContent).toBe(lines.join('\n'));
    fireEvent.click(screen.getByRole('button', { name: 'Show fewer lines' }));
    expect(result.textContent).toBe(lines.slice(0, RESULT_PREVIEW_LINES).join('\n'));
  });

  it('shows a command as `$ command` under its description, and its exit code', () => {
    const [entry] = entries([
      call(1, {
        input: { command: 'npm test', description: 'Run the unit tests' },
        output: ['Exit code 1', 'npm ERR! missing script: test'],
        outputIsError: true,
        resultState: 'failed',
      }),
    ]);
    expect(entry).toHaveTextContent(/^Bash · Call 1\(Run the unit tests\)Exit code 1/);
    const [input, result] = entry.querySelectorAll('pre');
    expect(input.textContent).toBe('npm test');
    expect(input.className).toContain("before:content-['$']");
    expect(input).not.toHaveTextContent('description');
    // The exit code line is the badge's; the result starts after it.
    expect(result.textContent).toBe('npm ERR! missing script: test');
  });

  it('says no exit code where a command recorded none, and reads a Codex one', () => {
    const [claude] = entries([call(1, { output: ['2 passed'] })]);
    expect(claude).not.toHaveTextContent('Exit code');
    cleanup();
    // A Codex command as stored: its command line is the input, its exit code
    // is on the result, and the transcript names the call Shell.
    const stored = (id: number, event_type: string, payload: Record<string, unknown>) => ({
      ...{ id, attempt_id: 1, seq: id, event_type, payload, created_at: null },
    });
    const { events } = toDisplayJob(RUNNING_JOB, {
      events: [
        stored(1, 'tool_use', {
          name: 'commandExecution',
          id: 'item-1',
          input: '/bin/bash -lc "cargo build"',
        }),
        stored(2, 'tool_result', {
          tool_use_id: 'item-1',
          content: 'error[E0308]',
          exit_code: 101,
          is_error: true,
        }),
      ],
    });
    const [codex] = entries(events);
    expect(codex).toHaveTextContent(/^Shell · Call 1Exit code 101/);
    const [input, result] = codex.querySelectorAll('pre');
    expect(input.textContent).toBe('/bin/bash -lc "cargo build"');
    expect(input.className).toContain("before:content-['$']");
    expect(result.textContent).toBe('error[E0308]');
  });

  it('shows the last lines of a long command result and opens to the ones before', () => {
    const lines = Array.from({ length: RESULT_PREVIEW_LINES + 5 }, (_, n) => `line ${n + 1}`);
    const [entry] = entries([call(1, { output: lines })]);
    const result = entry.querySelectorAll('pre')[1];
    expect(result.textContent).toBe(lines.slice(-RESULT_PREVIEW_LINES).join('\n'));

    const earlier = screen.getByRole('button', { name: '… +5 earlier lines' });
    expect(earlier).toHaveAttribute('aria-controls', result.id);
    // The toggle sits on the side the lines were cut from: before the result.
    expect(earlier.compareDocumentPosition(result) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(earlier);
    expect(result.textContent).toBe(lines.join('\n'));
  });

  it('shows the diff an edit asked for and the lines a write adds', () => {
    const [edit, write] = entries([
      call(1, {
        tool: 'Edit',
        input: {
          file_path: 'src/app.ts',
          old_string: 'const a = 1;\nconst b = 2;',
          new_string: 'const a = 1;\nconst b = 3;\nconst c = 4;',
        },
        output: ['The file src/app.ts has been updated.'],
      }),
      call(2, {
        tool: 'Write',
        input: { file_path: 'notes.md', content: '# Notes\n\nFirst line\n' },
        output: ['File created successfully at: notes.md'],
      }),
    ]);
    expect(edit).toHaveTextContent(/^Edit · Call 1\(src\/app\.ts\)\+2 −1/);
    const diff = within(edit).getByRole('group', { name: 'Change to src/app.ts' });
    expect(diff.textContent).toBe(
      ' const a = 1;Removed: -const b = 2;Added: +const b = 3;Added: +const c = 4;',
    );
    expect(edit).not.toHaveTextContent('old_string');

    expect(write).toHaveTextContent(/^Write · Call 2\(notes\.md\)\+3/);
    expect(write).not.toHaveTextContent('−');
    expect(within(write).getByLabelText('Change to notes.md').textContent).toBe(
      'Added: +# NotesAdded: + Added: +First line',
    );
  });

  it('names the file and lines a read asked for, with no arguments under it', () => {
    const [entry] = entries([
      call(1, {
        tool: 'Read',
        input: { file_path: 'src/app.ts', offset: 10, limit: 20 },
        output: ['    10→import x'],
      }),
    ]);
    expect(entry).toHaveTextContent(/^Read · Call 1\(src\/app\.ts\)lines 10–29/);
    expect(entry.querySelectorAll('pre')).toHaveLength(1);
    expect(entry).not.toHaveTextContent('offset');
  });

  it('does not fold a result only one line past the preview', () => {
    const lines = Array.from({ length: RESULT_PREVIEW_LINES + 1 }, (_, n) => `line ${n + 1}`);
    const [entry] = entries([call(1, { output: lines })]);
    expect(entry.querySelectorAll('pre')[1].textContent).toBe(lines.join('\n'));
    expect(screen.queryByRole('button', { name: /lines$/ })).not.toBeInTheDocument();
  });

  it('marks a failed result in its text and says a waiting call is waiting', () => {
    const [failed, waiting] = entries([
      call(1, { output: ['boom'], outputIsError: true, resultState: 'failed' }),
      call(2, { output: undefined, resultState: 'waiting' }),
    ]);
    expect(failed.querySelectorAll('pre')[1]).toHaveClass('text-rose-700');
    expect(failed).toHaveTextContent('Call failed');
    expect(waiting).toHaveTextContent('Still running. The result appears here when the call ends.');
  });
});
