// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { stepRow, stepTitles, stepToggle, workLine } from '@/test/chatSteps';
import { EventList } from './ChatMessages';
import { RowDisclosureProvider } from './steps/rowDisclosure';
import type { AgentEvent } from '../types';
import type { TranscriptPresentation } from './transcriptPresentation';

// What a rendering draws, counted where rows render: replies through Markdown, a step by what it
// reads, a subagent by its summary.
const drawn = vi.hoisted(() => ({ markdown: [] as string[], calls: new Set<unknown>() }));
vi.mock('@/components/ui/Markdown', async (importOriginal) => {
  const original = await importOriginal<typeof import('@/components/ui/Markdown')>();
  return {
    ...original,
    Markdown: (props: Parameters<typeof original.Markdown>[0]) => {
      drawn.markdown.push(props.text);
      return original.Markdown(props);
    },
  };
});
vi.mock('./toolSummary', async (importOriginal) => {
  const original = await importOriginal<typeof import('./toolSummary')>();
  return {
    ...original,
    toolSummary: (...args: Parameters<typeof original.toolSummary>) => {
      drawn.calls.add(args[0]);
      return original.toolSummary(...args);
    },
  };
});
vi.mock('./steps/stepReading', async (importOriginal) => {
  const original = await importOriginal<typeof import('./steps/stepReading')>();
  return {
    ...original,
    readStep: (...args: Parameters<typeof original.readStep>) => {
      for (const event of args[0]) drawn.calls.add(event);
      return original.readStep(...args);
    },
  };
});

afterEach(cleanup);

function toolsFixture(count = 300) {
  const serialize = vi.fn((command: string) => ({ command, timeout: 0 }));
  const joinOutput = vi.fn((output: string[], separator?: string) =>
    Array.prototype.join.call(output, separator),
  );
  const events: AgentEvent[] = Array.from({ length: count }, (_, index) => {
    const command = `inspect-file-${index}`;
    const output = [`File ${index}: ${'x'.repeat(8192)}`, 'Complete output preserved.'];
    output.join = (separator) => joinOutput(output, separator);
    // A tool whose details show its arguments as recorded; a command's show its command line.
    return {
      kind: 'tool_use',
      tool: 'Probe',
      detail: command,
      sourceEventId: index + 1,
      resultState: 'received',
      input: { command, toJSON: () => serialize(command) },
      output,
    };
  });
  return { events, serialize, joinOutput };
}

function Conversation({
  events,
  presentation,
  completed = false,
}: {
  events: AgentEvent[];
  presentation: TranscriptPresentation;
  completed?: boolean;
}) {
  const [draft, setDraft] = useState('');
  return (
    <>
      <EventList {...{ events, presentation, completed }} jobId="conversation" />
      <textarea
        aria-label="Draft"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
      />
    </>
  );
}

function typeDraft() {
  for (const value of ['h', 'he', 'hel', 'hell', 'hello']) {
    fireEvent.change(screen.getByRole('textbox', { name: 'Draft' }), { target: { value } });
  }
}

describe('transcript disclosure rendering work', () => {
  it('does not serialize or mount closed evidence while the surrounding draft changes', () => {
    const { events, serialize, joinOutput } = toolsFixture();
    render(<Conversation events={events} presentation="standard" />);
    // The first rows are drawn. The reading place of every other is on the line that folds it.
    expect(stepTitles()).toHaveLength(5);
    expect(document.querySelectorAll('[data-block-key]')).toHaveLength(events.length);
    fireEvent.click(screen.getByRole('button', { name: '295 more steps' }));
    expect(stepTitles()).toHaveLength(events.length);
    expect(document.querySelectorAll('[data-block-key]')).toHaveLength(events.length);
    expect(document.querySelectorAll('pre')).toHaveLength(0);
    expect(serialize).not.toHaveBeenCalled();
    // A row says the first line of its result, so each output is read once.
    const read = joinOutput.mock.calls.length;
    typeDraft();
    expect(serialize).not.toHaveBeenCalled();
    expect(joinOutput).toHaveBeenCalledTimes(read);

    fireEvent.click(stepToggle(/inspect-file-299/));
    const row = stepRow(/inspect-file-299/);
    expect(document.querySelectorAll('pre')).toHaveLength(2);
    expect(serialize.mock.calls.every(([command]) => command === 'inspect-file-299')).toBe(true);
    expect(row).toHaveTextContent('"command": "inspect-file-299"');
    expect(row).toHaveTextContent('"timeout": 0');
    expect(within(row).getByRole('group', { name: 'Result' }).textContent).toBe(
      `File 299: ${'x'.repeat(8192)}\nComplete output preserved.`,
    );
    const [serialized, joined] = [serialize.mock.calls.length, joinOutput.mock.calls.length];
    expect(serialized).toBeGreaterThan(0);
    typeDraft();
    expect(serialize).toHaveBeenCalledTimes(serialized);
    expect(joinOutput).toHaveBeenCalledTimes(joined);

    fireEvent.click(stepToggle(/inspect-file-299/));
    expect(document.querySelectorAll('pre')).toHaveLength(0);
    typeDraft();
    expect(serialize).toHaveBeenCalledTimes(serialized);
    expect(joinOutput).toHaveBeenCalledTimes(joined);
  });

  it('leaves the open evidence of every row alone while the surrounding draft changes', () => {
    const { events, serialize, joinOutput } = toolsFixture();
    render(<Conversation events={events} presentation="detailed" />);
    expect(document.querySelectorAll('pre')).toHaveLength(events.length * 2);
    const [serialized, joined] = [serialize.mock.calls.length, joinOutput.mock.calls.length];
    typeDraft();
    expect(serialize).toHaveBeenCalledTimes(serialized);
    expect(joinOutput).toHaveBeenCalledTimes(joined);
  });

  it('unmounts the rows of a folded line, and restores what was open in it', () => {
    const { events, serialize, joinOutput } = toolsFixture();
    const allEvents: AgentEvent[] = [
      { kind: 'thinking', text: 'Review **each file**.', sourceEventId: 1000 },
      ...events,
      { kind: 'message', text: 'Review complete.', sourceEventId: 1001 },
    ];
    render(
      <RowDisclosureProvider>
        <Conversation events={allEvents} presentation="compact" completed />
      </RowDisclosureProvider>,
    );
    const line = workLine('300 steps');
    const body = document.getElementById(line.getAttribute('aria-controls')!);
    expect(body).toBeEmptyDOMElement();
    expect(screen.getByText('Review complete.')).toBeVisible();
    drawn.calls.clear();
    typeDraft();
    expect(drawn.calls.size).toBe(0);
    expect(serialize).not.toHaveBeenCalled();
    expect(joinOutput).not.toHaveBeenCalled();

    fireEvent.click(line);
    expect(stepTitles()).toHaveLength(events.length);
    fireEvent.click(stepToggle(/inspect-file-299/));
    expect(document.querySelectorAll('pre')).toHaveLength(2);
    line.focus();
    fireEvent.click(line);
    expect(workLine('300 steps')).toHaveFocus();
    expect(body).toBeEmptyDOMElement();

    fireEvent.click(line);
    expect(stepToggle(/inspect-file-299/)).toHaveAttribute('aria-expanded', 'true');
    expect(document.querySelectorAll('pre')).toHaveLength(2);
    expect(drawn.markdown).not.toContain('Review **each file**.');
  });

  it('shows updated results and uses the current inspection action after a row changes', () => {
    const { events } = toolsFixture(1);
    const firstInspect = vi.fn();
    const latestInspect = vi.fn();
    const props = { events, jobId: 'conversation', presentation: 'detailed' as const };
    const inspect = () =>
      fireEvent.click(screen.getByRole('button', { name: /^Open in Trajectory: / }));
    const { rerender } = render(<EventList {...props} onInspectEvent={firstInspect} />);
    inspect();
    expect(firstInspect).toHaveBeenCalledWith(events[0], 'conversation');

    const latest = { ...events[0], output: ['Latest complete result.'] } as AgentEvent;
    rerender(<EventList {...props} events={[latest]} onInspectEvent={latestInspect} />);
    expect(screen.getByRole('group', { name: 'Result' })).toHaveTextContent(
      'Latest complete result.',
    );
    inspect();
    expect(firstInspect).toHaveBeenCalledTimes(1);
    expect(latestInspect).toHaveBeenCalledWith(latest, 'conversation');
  });

  it('draws again only the rows a streamed event changed', () => {
    const inspect = vi.fn();
    const rows: AgentEvent[] = Array.from({ length: 60 }, (_, index): AgentEvent[] => [
      { kind: 'message', text: `Reply ${index}`, attemptNo: 1, sourceEventId: index * 3 + 1 },
      { kind: 'thinking', text: `Thought ${index}`, attemptNo: 1, sourceEventId: index * 3 + 2 },
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: `ls ${index}`,
        resultState: 'received',
        output: ['ok'],
        attemptNo: 1,
        sourceEventId: index * 3 + 3,
      },
    ]).flat();
    // As the job page draws its turn: a new row function on every render.
    const list = (events: AgentEvent[]) => (
      <EventList events={events} jobId="job" presentation="standard" onInspectEvent={inspect} />
    );
    const view = render(list(rows));
    drawn.markdown = [];
    drawn.calls.clear();

    // The last call's result arrives, and a reply follows it.
    const last = rows.length - 1;
    const answered = { ...rows[last], output: ['ok', 'done'] } as AgentEvent;
    const reply: AgentEvent = {
      kind: 'message',
      text: 'Reply 60',
      attemptNo: 1,
      sourceEventId: 999,
    };
    view.rerender(list([...rows.slice(0, last), answered, reply]));

    expect(drawn.markdown).toEqual(['Reply 60']);
    expect([...drawn.calls]).toEqual([answered]);
    expect(screen.getByText('Reply 60')).toBeVisible();
    expect(stepTitles()).toHaveLength(60);
  });

  it('draws again only the subagent whose call a streamed event changed', () => {
    const start = (id: string, description: string, sourceEventId: number): AgentEvent => ({
      kind: 'tool_use',
      tool: 'Agent',
      id,
      detail: description,
      input: { description, prompt: description },
      resultState: 'waiting',
      sourceEventId,
    });
    const read = (parentToolUseId: string, sourceEventId: number): AgentEvent => ({
      kind: 'tool_use',
      tool: 'Read',
      detail: `${parentToolUseId} ${sourceEventId}`,
      input: { file_path: `${parentToolUseId}-${sourceEventId}.ts` },
      resultState: 'waiting',
      parentToolUseId,
      sourceEventId,
    });
    const rows = [
      start('be', 'Review the backend', 1),
      start('fe', 'Review the frontend', 2),
      ...[3, 5, 7].map((id) => read('be', id)),
      ...[4, 6, 8].map((id) => read('fe', id)),
    ];
    const list = (events: AgentEvent[]) => (
      <EventList events={events} jobId="job" presentation="standard" />
    );
    const view = render(list(rows));
    drawn.calls.clear();

    // The frontend subagent's latest call returns.
    const last = rows.length - 1;
    const answered = { ...rows[last], resultState: 'received', output: ['ok'] } as AgentEvent;
    view.rerender(list([...rows.slice(0, last), answered]));

    // The frontend subagent's row draws again; the backend's is left as it was.
    const backend = rows.filter(
      (event) => event.kind === 'tool_use' && (event.id === 'be' || event.parentToolUseId === 'be'),
    );
    expect(drawn.calls.size).toBeGreaterThan(0);
    expect([...drawn.calls].filter((event) => backend.includes(event as AgentEvent))).toEqual([]);
    fireEvent.click(stepToggle('Review the frontend'));
    expect(stepToggle('Read fe-8.ts')).not.toHaveTextContent('Running');
  });
});
