// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { EventList, EventRow } from './ChatMessages';
import type { AgentEvent } from '../types';
import type { TranscriptPresentation } from './transcriptPresentation';

// What a rendering draws, counted where rows render: replies and opened
// reasoning through Markdown, tool chips through their summary.
const drawn = vi.hoisted(() => ({ markdown: [] as string[], summarized: new Set<unknown>() }));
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
      drawn.summarized.add(args[0]);
      return original.toolSummary(...args);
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

const renderEvent = (event: AgentEvent, _index: number, blockKey: string) => (
  <EventRow event={event} blockKey={blockKey} />
);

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
      <EventList {...{ events, presentation, completed, renderEvent }} jobId="conversation" />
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
  it('does not serialize or mount closed tool details while the surrounding draft changes', () => {
    const { events, serialize, joinOutput } = toolsFixture();
    render(<Conversation events={events} presentation="standard" />);
    // The run shows its latest two chips and folds the rest into one chip,
    // while every call keeps its reading anchor.
    expect(screen.getAllByRole('listitem')).toHaveLength(3);
    expect(document.querySelectorAll('[data-block-key]')).toHaveLength(events.length);
    const show = screen.getByRole('button', { name: 'Show tool calls' });
    const detailsId = show.getAttribute('aria-controls')!;
    expect(document.getElementById(detailsId)).toHaveAttribute('hidden');
    expect(document.querySelectorAll('pre')).toHaveLength(0);
    typeDraft();
    expect(serialize).not.toHaveBeenCalled();
    expect(joinOutput).not.toHaveBeenCalled();

    fireEvent.click(show);
    expect(screen.getByRole('button', { name: 'Hide tool calls' })).toHaveAttribute(
      'aria-controls',
      detailsId,
    );
    expect(document.querySelectorAll('pre')).toHaveLength(events.length * 2);
    expect(serialize).toHaveBeenCalledTimes(events.length);
    expect(joinOutput).toHaveBeenCalledTimes(events.length);
    const details = document.getElementById(detailsId)!;
    expect(details).toHaveTextContent('"command": "inspect-file-299"');
    expect(details).toHaveTextContent('"timeout": 0');
    expect(details.querySelector('pre:nth-of-type(2)')?.textContent).toBe(
      `File 0: ${'x'.repeat(8192)}\nComplete output preserved.`,
    );
    typeDraft();
    expect(serialize).toHaveBeenCalledTimes(events.length);
    expect(joinOutput).toHaveBeenCalledTimes(events.length);

    fireEvent.click(screen.getByRole('button', { name: 'Hide tool calls' }));
    expect(document.querySelectorAll('pre')).toHaveLength(0);
    typeDraft();
    expect(serialize).toHaveBeenCalledTimes(events.length);
    expect(joinOutput).toHaveBeenCalledTimes(events.length);
  });

  it('unmounts folded compact process and restores open reasoning and tools when reopened', () => {
    const { events, serialize, joinOutput } = toolsFixture();
    const allEvents: AgentEvent[] = [
      { kind: 'thinking', text: 'Review **each file**.', sourceEventId: 1000 },
      ...events,
      { kind: 'message', text: 'Review complete.', sourceEventId: 1001 },
    ];
    render(<Conversation events={allEvents} presentation="compact" completed />);
    const showProcess = screen.getByRole('button', { name: 'Show process (301)' });
    const processId = showProcess.getAttribute('aria-controls')!;
    expect(document.getElementById(processId)).toBeEmptyDOMElement();
    expect(screen.queryByLabelText('Agent reasoning')).not.toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Tool calls' })).not.toBeInTheDocument();
    expect(screen.getByText('Review complete.')).toBeVisible();
    typeDraft();
    expect(serialize).not.toHaveBeenCalled();
    expect(joinOutput).not.toHaveBeenCalled();

    fireEvent.click(showProcess);
    const reasoning = screen.getByLabelText('Agent reasoning') as HTMLDetailsElement;
    reasoning.open = true;
    fireEvent(reasoning, new Event('toggle'));
    fireEvent.click(screen.getByRole('button', { name: 'Show tool calls' }));
    expect(serialize).toHaveBeenCalledTimes(events.length);
    expect(within(reasoning).getByText('each file')).toBeVisible();
    const hideProcess = screen.getByRole('button', { name: 'Hide process (301)' });
    hideProcess.focus();
    fireEvent.click(hideProcess);
    expect(screen.getByRole('button', { name: 'Show process (301)' })).toHaveFocus();
    expect(document.getElementById(processId)).toBeEmptyDOMElement();
    expect(document.querySelectorAll('pre')).toHaveLength(0);
    typeDraft();
    expect(serialize).toHaveBeenCalledTimes(events.length);

    fireEvent.click(screen.getByRole('button', { name: 'Show process (301)' }));
    expect(screen.getByLabelText('Agent reasoning')).toHaveAttribute('open');
    expect(screen.getByRole('button', { name: 'Hide tool calls' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(
      screen.getByText(`File 299: ${'x'.repeat(8192)} Complete output preserved.`),
    ).toBeVisible();
    expect(serialize).toHaveBeenCalledTimes(events.length * 2);
  });

  it('defers raw activity-card arguments until the native disclosure opens', () => {
    const serialize = vi.fn(() => ({ plan: [{ step: 'Review', status: 'completed' }] }));
    const event: AgentEvent = {
      kind: 'tool_use',
      tool: 'update_plan',
      detail: 'Review',
      input: { plan: [{ step: 'Review', status: 'completed' }], toJSON: serialize },
      output: ['Plan recorded.'],
      resultState: 'received',
      sourceEventId: 1,
    };
    const { rerender } = render(
      <EventRow event={event} blockKey="activity" presentation="standard" />,
    );
    const details = screen.getByText('Call details').closest('details')!;
    expect(details.querySelectorAll('pre')).toHaveLength(0);
    rerender(<EventRow event={event} blockKey="activity" presentation="standard" />);
    expect(serialize).not.toHaveBeenCalled();

    details.open = true;
    fireEvent(details, new Event('toggle'));
    expect(serialize).toHaveBeenCalledTimes(1);
    expect(details).toHaveTextContent('"status": "completed"');
    expect(within(details).getByText('Plan recorded.')).toBeVisible();
    details.open = false;
    fireEvent(details, new Event('toggle'));
    expect(details.querySelectorAll('pre')).toHaveLength(0);
  });

  it('shows updated results and uses the current inspection action after a memoized group changes', () => {
    const { events } = toolsFixture(1);
    const firstInspect = vi.fn();
    const latestInspect = vi.fn();
    // Detailed lists the calls under their chips; Standard leaves them to Step details.
    const props = { events, jobId: 'conversation', renderEvent, presentation: 'detailed' as const };
    const { rerender } = render(<EventList {...props} onInspectEvent={firstInspect} />);
    fireEvent.click(screen.getByRole('button', { name: 'Inspect Probe: inspect-file-0' }));
    expect(firstInspect).toHaveBeenCalledWith(events[0], 'conversation');

    const latest = { ...events[0], output: ['Latest complete result.'] } as AgentEvent;
    rerender(<EventList {...props} events={[latest]} onInspectEvent={latestInspect} />);
    expect(screen.getByRole('button', { name: 'Hide tool call' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getByText('Latest complete result.')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Inspect Probe: inspect-file-0' }));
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
      <EventList
        events={events}
        jobId="job"
        presentation="standard"
        onInspectEvent={inspect}
        renderEvent={(event, _index, blockKey) => (
          <EventRow
            event={event}
            blockKey={blockKey}
            jobId="job"
            presentation="standard"
            onInspectEvent={inspect}
          />
        )}
      />
    );
    const view = render(list(rows));
    drawn.markdown = [];
    drawn.summarized.clear();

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
    expect([...drawn.summarized]).toEqual([answered]);
    expect(screen.getByText('Reply 60')).toBeVisible();
    expect(screen.getAllByRole('listitem')).toHaveLength(60);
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
      <EventList
        events={events}
        jobId="job"
        presentation="standard"
        showActivityDetails={false}
        renderEvent={renderEvent}
      />
    );
    const view = render(list(rows));
    drawn.summarized.clear();

    // The frontend subagent's latest call returns.
    const last = rows.length - 1;
    const answered = { ...rows[last], resultState: 'received', output: ['ok'] } as AgentEvent;
    view.rerender(list([...rows.slice(0, last), answered]));

    // The frontend subagent's run draws again; the backend's is left as it was.
    const backend = rows.filter(
      (event) => event.kind === 'tool_use' && (event.id === 'be' || event.parentToolUseId === 'be'),
    );
    expect(drawn.summarized.has(answered)).toBe(true);
    expect([...drawn.summarized].filter((event) => backend.includes(event as AgentEvent))).toEqual(
      [],
    );
    expect(screen.getByTitle('Read: fe-8.ts · Result received')).toBeInTheDocument();
  });
});
