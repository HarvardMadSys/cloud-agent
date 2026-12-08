// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentEvent } from '../types';
import { EventList, EventRow } from './ChatMessages';
import type { TranscriptPresentation } from './transcriptPresentation';

// A chip says what kind of tool a call used, the tool's name and what the call
// ran on, how long it took, and how it ended as its record says. A received
// result draws no mark: receiving one says nothing of success.

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

const jobId = 'ajob_1';
const renderEvent = (event: AgentEvent, _index: number, blockKey: string) => (
  <EventRow event={event} blockKey={blockKey} />
);

function call(sourceEventId: number, change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Read',
    detail: `file ${sourceEventId}`,
    input: { file_path: `file ${sourceEventId}` },
    output: ['contents'],
    resultState: 'received',
    sourceEventId,
    ...change,
  };
}

function chips(events: AgentEvent[], presentation?: TranscriptPresentation): HTMLElement[] {
  render(<EventList {...{ events, jobId, renderEvent, presentation }} />);
  return within(screen.getByRole('list', { name: 'Tool calls' })).getAllByRole('listitem');
}

/** The mark a chip ends with: how its call ended, and whether its words show. */
function outcome(chip: HTMLElement) {
  const mark = chip.querySelector<HTMLElement>('[data-outcome]')!;
  return {
    outcome: mark.dataset.outcome,
    drawn: mark.querySelector('svg') !== null,
    words: mark.textContent,
    wordsShown: !mark.querySelector('.sr-only'),
  };
}

afterEach(cleanup);

describe('a tool call chip', () => {
  it('names its tool, then what the call ran on, with the kind of tool it is', () => {
    const all = chips(
      [
        call(1),
        call(2, { tool: 'Grep', input: { pattern: 'next_cursor', path: 'apps' } }),
        call(3, { tool: 'Bash', input: { command: 'npm test' } }),
        call(4, { tool: 'WebFetch', input: { url: 'https://example.com/docs' } }),
      ],
      'detailed',
    );

    expect(all.slice(0, 4).map((chip) => chip.querySelector('svg')?.dataset.toolKind)).toEqual([
      'read',
      'search',
      'command',
      'web',
    ]);
    expect(within(all[1]).getByText('Grep')).toBeVisible();
    expect(within(all[1]).getByText('next_cursor in apps')).toBeVisible();
    expect(all[1]).toHaveAttribute('title', 'Grep: next_cursor in apps · Result received');
    expect(all[3]).toHaveTextContent(/^WebFetch https:\/\/example\.com\/docsResult received$/);
  });

  it('shows the tool alone in Compact, keeping what it ran on for its tooltip', () => {
    const [chip] = chips([call(1, { tool: 'Bash', input: { command: 'npm test' } })], 'compact');

    expect(chip).toHaveTextContent(/^BashResult received$/);
    expect(chip).toHaveAttribute('title', 'Bash: npm test · Result received');
  });

  it('names an MCP tool by its own name, after the server it belongs to', () => {
    const [claude, codex] = chips([
      call(1, {
        tool: 'mcp__github__create_pull_request',
        input: { title: 'Fix it' },
        detail: JSON.stringify({ title: 'Fix it' }),
      }),
      call(2, { tool: 'task', mcpServer: 'tracker', input: { description: 'File the bug' } }),
    ]);

    expect(claude).toHaveTextContent(/^github · create_pull_requestResult received$/);
    expect(claude.querySelector('svg')).toHaveAttribute('data-tool-kind', 'mcp');
    expect(codex).toHaveTextContent(/^tracker · task File the bugResult received$/);
    expect(codex.querySelector('svg')).toHaveAttribute('data-tool-kind', 'mcp');
  });

  it('marks how each call ended, and says so in words where a reader must notice', () => {
    const events = [
      call(1),
      call(2, { resultState: 'failed', outputIsError: true }),
      call(3, { resultState: 'cancelled', output: undefined }),
      call(4, { resultState: 'unknown', output: undefined }),
      call(5, { resultState: 'not_recorded', output: undefined }),
      call(6, { resultState: 'waiting', output: undefined }),
    ];
    render(<EventList {...{ events, jobId, renderEvent }} presentation="detailed" />);
    const list = screen.getByRole('list', { name: 'Tool calls' });
    const marks = within(list).getAllByRole('listitem').slice(0, 6).map(outcome);

    expect(marks).toEqual([
      { outcome: 'received', drawn: false, words: 'Result received', wordsShown: false },
      { outcome: 'failed', drawn: true, words: 'Call failed', wordsShown: true },
      { outcome: 'cancelled', drawn: true, words: 'Call interrupted', wordsShown: true },
      { outcome: 'unknown', drawn: true, words: 'Pairing unknown', wordsShown: true },
      { outcome: 'not_recorded', drawn: true, words: 'Result not recorded', wordsShown: false },
      { outcome: 'waiting', drawn: true, words: 'Waiting for result', wordsShown: false },
    ]);
  });

  it('shows how long a call took once it took a second or more', () => {
    const [quick, slow, minutes, unknown] = chips(
      [
        call(1, { durationMs: 420 }),
        call(2, { durationMs: 1500 }),
        call(3, { durationMs: 95_000 }),
        call(4),
      ],
      'detailed',
    );

    expect(quick).not.toHaveTextContent('420ms');
    expect(within(slow).getByText('1.5s')).toBeVisible();
    expect(within(minutes).getByText('1m 35s')).toBeVisible();
    expect(unknown).toHaveTextContent(/^Read file 4Result received$/);
  });

  it("says a call is a subagent's only where it is not drawn under the call that started it", () => {
    const [chip] = chips([call(1, { parentToolUseId: 'toolu_unknown' })]);

    expect(within(chip).getByText('Subagent tool')).toHaveAttribute(
      'title',
      'Delegated by toolu_unknown',
    );
  });

  it('keeps ended, ambiguous and interrupted generic calls from appearing to wait', () => {
    render(
      <EventList
        jobId={jobId}
        renderEvent={renderEvent}
        events={[
          {
            kind: 'tool_use',
            tool: 'Bash',
            detail: 'ended',
            sourceEventId: 1,
            resultState: 'not_recorded',
          },
          {
            kind: 'tool_use',
            tool: 'Read',
            detail: 'ambiguous',
            sourceEventId: 2,
            resultState: 'unknown',
          },
          {
            kind: 'tool_use',
            tool: 'Write',
            detail: 'interrupted',
            sourceEventId: 3,
            resultState: 'cancelled',
          },
        ]}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Show tool calls' }));
    const hide = screen.getByRole('button', { name: 'Hide tool calls' });
    const details = document.getElementById(hide.getAttribute('aria-controls')!)!;
    expect(within(details).getByText('Result not recorded')).toBeVisible();
    expect(within(details).getByText('Pairing unknown')).toBeVisible();
    expect(within(details).getByText('Call interrupted')).toBeVisible();
    expect(screen.queryByText('Waiting for the tool result…')).not.toBeInTheDocument();
  });

  it("heads each call's details with its duration and, beside its output, how it ended", () => {
    render(
      <EventList
        jobId={jobId}
        renderEvent={renderEvent}
        events={[
          call(1, { tool: 'Bash', input: { command: 'false' }, durationMs: 2000 }),
          call(2, { tool: 'Bash', resultState: 'failed', outputIsError: true, output: ['boom'] }),
        ]}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Show tool calls' }));
    const [first, second] = screen
      .getAllByText(/· Call \d$/)
      .map((heading) => heading.closest('p')!);

    expect(within(first).getByText('2s')).toBeVisible();
    expect(first.querySelector('[data-outcome]')).toHaveAttribute('data-outcome', 'received');
    expect(within(second).getByText('Call failed')).toBeVisible();
    expect(screen.getByText('boom')).toBeVisible();
  });
});
