// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ToolUseEvent } from '../../types';
import { RowDisclosureProvider } from './rowDisclosure';
import { StepEvidence } from './StepEvidence';
import { DIFF_LINES, FAILED_OUTPUT_LINES, OUTPUT_LINES } from './types';

const jobId = 'ajob_1';

function call(change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Bash',
    detail: 'npm test',
    input: { command: 'npm test' },
    output: ['ok'],
    resultState: 'received',
    ...change,
  };
}

const FAILED = { resultState: 'failed', outputIsError: true } as const;
const numbered = (count: number, word = 'line') =>
  Array.from({ length: count }, (_, index) => `${word} ${index + 1}`);
const written = (lines: string[]) =>
  call({ tool: 'Write', input: { file_path: 'src/app.ts', content: `${lines.join('\n')}\n` } });
const edited = (number: number, change: Partial<ToolUseEvent> = {}) =>
  call({
    tool: 'Edit',
    input: { file_path: 'src/app.ts', old_string: `old ${number}`, new_string: `new ${number}` },
    output: ['The file src/app.ts has been updated.'],
    ...change,
  });

function evidence(events: ToolUseEvent[], onInspectEvent?: () => void) {
  return (
    <StepEvidence
      calls={events.map((event, index) => ({ event, blockKey: `block:${index}` }))}
      rowKey="row:1"
      title="Run the tests"
      {...{ jobId, onInspectEvent }}
    />
  );
}
const show = (...events: ToolUseEvent[]) => render(evidence(events));
const text = (name: string) => screen.getByRole('group', { name }).textContent;
const button = (name: string | RegExp) => screen.getByRole('button', { name });

afterEach(cleanup);

describe('the evidence of a command', () => {
  it('shows the command, then the last lines it printed', () => {
    const output = numbered(OUTPUT_LINES + 5);
    show(call({ output }));
    expect(text('Command')).toBe('$ npm test');
    expect(text('Result')).toBe(output.slice(-OUTPUT_LINES).join('\n'));

    const earlier = button('Show 5 earlier lines');
    expect(earlier).toHaveAttribute('aria-expanded', 'false');
    expect(earlier).toHaveAttribute(
      'aria-controls',
      screen.getByRole('group', { name: 'Result' }).id,
    );
    fireEvent.click(earlier);
    expect(text('Result')).toBe(output.join('\n'));
    fireEvent.click(button('Show less'));
    expect(text('Result')).toBe(output.slice(-OUTPUT_LINES).join('\n'));
  });

  it('does not fold a single line away', () => {
    const output = numbered(OUTPUT_LINES + 1);
    show(call({ output }));
    expect(text('Result')).toBe(output.join('\n'));
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('shows more of a failed one, and its exit code once', () => {
    const output = numbered(FAILED_OUTPUT_LINES + 2);
    show(call({ ...FAILED, output: ['Exit code 2', ...output] }));
    expect(text('Result')).toBe(output.slice(-FAILED_OUTPUT_LINES).join('\n'));
    expect(screen.getAllByText('Exit code 2')).toHaveLength(1);
    expect(button('Show 2 earlier lines')).toBeVisible();
  });

  it('gives no exit code of one that did not fail', () => {
    show(call({ exitCode: 0 }));
    expect(screen.queryByText(/Exit code/)).toBeNull();
  });

  it('keeps the indent of its first line and drops colour codes', () => {
    show(call({ output: ['   4 the', '\u001b[32m   3 and\u001b[0m'] }));
    expect(text('Result')).toBe('   4 the\n   3 and');
  });

  it('unwraps the shell Codex runs it in', () => {
    show(call({ tool: 'Shell', input: { command: "/bin/bash -lc 'npm test'" } }));
    expect(text('Command')).toBe('$ npm test');
  });

  it.each([
    [{ output: undefined, resultState: 'waiting' }, /^Still running\./],
    [{ output: undefined, resultState: 'not_recorded' }, 'Result not recorded'],
    [
      { output: undefined, resultState: 'not_recorded', stoppedByOwner: true },
      'No output was recorded before the call stopped.',
    ],
    [
      { output: ['The user stopped this.'], resultState: 'cancelled', outputIsError: true },
      'No output was recorded before the call stopped.',
    ],
    [{ output: [''] }, 'No output text recorded.'],
  ] satisfies [Partial<ToolUseEvent>, string | RegExp][])(
    'says what is missing (%#)',
    (of, words) => {
      show(call(of));
      expect(screen.getByText(words)).toBeVisible();
      expect(screen.queryByText('The user stopped this.')).toBeNull();
    },
  );

  it('says when the stored output was cut, in place of the notice stored with it', () => {
    show(
      call({
        outputTruncated: true,
        output: ['first', '', '[Content truncated: event payload exceeded 256 KiB.]'],
      }),
    );
    expect(text('Result')).toBe('first');
    expect(screen.getByRole('note')).toHaveTextContent('The stored output was cut short.');
  });

  it('shows a cut output from its start, as what is stored of it', () => {
    // Codex, pi and ACP results keep 4,000 characters, and nothing marks the cut.
    const output = numbered(600).join('\n').slice(0, 4000).split('\n');
    show(call({ output }));
    expect(text('Result')).toBe(output.slice(0, OUTPUT_LINES).join('\n'));
    expect(screen.queryByRole('button', { name: /earlier|Show all \d+ lines/ })).toBeNull();
    expect(button(`Show all ${output.length} stored lines`)).toBeVisible();
    expect(screen.getByRole('note')).toHaveTextContent('The stored output was cut short.');
  });

  it('shows the start Claude Code returns of an output it stored in a file', () => {
    const lines = ['<persisted-output>', 'Output too large (37KB).', 'foo', '</persisted-output>'];
    show(call({ output: lines }));
    expect(text('Result')).toBe('Output too large (37KB).\nfoo');
    expect(screen.getByRole('note')).toBeVisible();
  });

  it('keeps what the reader opened when it is drawn again', () => {
    const events = [call({ output: numbered(30) })];
    const { rerender } = render(<RowDisclosureProvider>{evidence(events)}</RowDisclosureProvider>);
    fireEvent.click(button('Show 20 earlier lines'));
    rerender(<RowDisclosureProvider>{null}</RowDisclosureProvider>);
    rerender(<RowDisclosureProvider>{evidence(events)}</RowDisclosureProvider>);
    expect(button('Show less')).toHaveAttribute('aria-expanded', 'true');
  });
});

describe('the evidence of a change', () => {
  const diffLines = () =>
    screen.getByRole('group', { name: 'Change to src/app.ts' }).querySelectorAll('code > span');

  it('shows the first lines of its diff, and all of them on request', () => {
    show(written(numbered(68)));
    expect(diffLines()).toHaveLength(DIFF_LINES);
    fireEvent.click(button('Show all 68 lines'));
    expect(diffLines()).toHaveLength(68);
    fireEvent.click(button('Show less'));
    expect(diffLines()).toHaveLength(DIFF_LINES);
  });

  it('shows every line of a file longer than the inspector draws', () => {
    show(written(numbered(300)));
    fireEvent.click(button('Show all 300 lines'));
    expect(diffLines()).toHaveLength(300);
    expect(screen.queryByText(/not shown/)).toBeNull();
  });

  it('leaves out a result that only says it went through, and shows any other', () => {
    show(edited(1));
    expect(screen.queryByRole('group', { name: 'Result' })).toBeNull();
    cleanup();
    show(edited(1, { ...FAILED, output: ['<tool_use_error>String not found.</tool_use_error>'] }));
    expect(text('Result')).toBe('String not found.');
  });

  it('shows the first of several edits, and the others on request', () => {
    show(...numbered(6).map((_, index) => edited(index + 1)));
    expect(screen.getByText('Edit 1 of 6')).toBeVisible();
    expect(screen.queryByText('Edit 2 of 6')).toBeNull();
    fireEvent.click(button('Show the other 5 edits'));
    expect(screen.getAllByRole('group', { name: 'Change to src/app.ts' })).toHaveLength(6);
    fireEvent.click(button('Show less'));
    expect(button('Show the other 5 edits')).toBeVisible();
  });

  it('keeps a failed edit in view, under its own number', () => {
    show(edited(1), edited(2), edited(3, { ...FAILED, output: ['String not found.'] }));
    expect(screen.getByText('Edit 3 of 3')).toBeVisible();
    expect(text('Result')).toBe('String not found.');
    expect(button('Show the other edit')).toBeVisible();
  });
});

describe('the evidence of any other call', () => {
  it('shows the lines a read asked for and the first it returned', () => {
    const output = numbered(40);
    show(call({ tool: 'Read', input: { file_path: 'src/app.ts', offset: 5, limit: 40 }, output }));
    expect(screen.getByText('src/app.ts')).toBeVisible();
    expect(screen.getByText('lines 5–44')).toBeVisible();
    expect(text('Result')).toBe(output.slice(0, OUTPUT_LINES).join('\n'));
    fireEvent.click(button('Show all 40 lines'));
    expect(text('Result')).toBe(output.join('\n'));
  });

  it('shows the arguments and the result, both cut', () => {
    const input = { pattern: 'TODO', paths: numbered(20) };
    show(call({ tool: 'Grep', input, output: numbered(15) }));
    const argument = JSON.stringify(input, null, 2).split('\n');
    expect(text('Tool call')).toBe(argument.slice(0, OUTPUT_LINES).join('\n'));
    expect(text('Result')).toBe(numbered(OUTPUT_LINES).join('\n'));
    expect(button(`Show all ${argument.length} lines`)).toBeVisible();
    expect(button('Show all 15 lines')).toBeVisible();
  });

  it('shows a question with its options, and which of them the owner chose', () => {
    const question = 'How should I go on?';
    const options = [{ label: 'Write it only', description: 'Uncompiled.' }, { label: 'Retry' }];
    const ask = (output: string) =>
      call({
        tool: 'AskUserQuestion',
        input: { questions: [{ question, options }] },
        output: [output],
      });
    const { unmount } = show(ask(`"${question}"="Write it only"`));
    const choices = () => screen.getAllByRole('listitem').map((item) => item.textContent);
    expect(screen.getByText(question)).toBeVisible();
    expect(choices()).toEqual(['✓Write it only (chosen) Uncompiled.', '·Retry']);
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    unmount();

    // In the owner's own words.
    const own = show(ask(`"${question}"="Ask me tomorrow"`));
    expect(choices().at(-1)).toBe('✓Ask me tomorrow (chosen)');
    own.unmount();

    // What came back in place of an answer.
    show(ask('The user is away.'));
    expect(text('Result')).toBe('The user is away.');
  });

  it('reads a delegation as its instructions and what came back', () => {
    show(
      call({
        tool: 'Task',
        input: { description: 'Review the parser', prompt: 'Look for bugs' },
        output: ['Two bugs found.'],
      }),
    );
    const region = screen.getByRole('region', { name: 'Delegate to a subagent' });
    expect(region).toHaveTextContent('Review the parser');
    expect(within(region).getByText('Look for bugs')).toBeInTheDocument();
    expect(screen.getByText('Two bugs found.')).toBeVisible();
    expect(screen.queryByRole('group', { name: 'Result' })).toBeNull();
  });

  it('shows why a delegation without a reply of its own failed', () => {
    show(
      call({
        tool: 'spawn_agent',
        input: { message: 'Go' },
        ...FAILED,
        output: ['Too many agents'],
      }),
    );
    expect(text('Result')).toBe('Too many agents');
  });
});

describe('the way to Trajectory', () => {
  it('opens the call it is under', () => {
    const inspect = vi.fn();
    const event = call();
    render(evidence([event], inspect));
    const open = button('Open in Trajectory: Run the tests');
    expect(open).toHaveTextContent(/^Open in Trajectory$/);
    fireEvent.click(open);
    expect(inspect).toHaveBeenCalledExactlyOnceWith(event, jobId);
  });

  it('is there for each edit of a merged row', () => {
    const inspect = vi.fn();
    const events = [edited(1), edited(2), edited(3)];
    render(evidence(events, inspect));
    fireEvent.click(button('Show the other 2 edits'));
    fireEvent.click(button('Open in Trajectory: Edit 3 of 3'));
    expect(inspect).toHaveBeenCalledExactlyOnceWith(events[2], jobId);
  });

  it('is left out where nothing can open it', () => {
    show(call());
    expect(screen.queryByRole('button', { name: /Trajectory/ })).toBeNull();
  });
});
