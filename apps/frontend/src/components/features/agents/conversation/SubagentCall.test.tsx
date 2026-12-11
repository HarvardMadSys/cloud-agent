// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import type { AgentEvent } from '../types';
import { EventList, EventRow } from './ChatMessages';
import { SubagentLinks } from './SubagentSwitch';
import type { TranscriptPresentation } from './transcriptPresentation';

// A call that starts a subagent is where that subagent's work begins, so the
// calls the subagent made are drawn under it, apart from the main agent's
// calls and from another subagent's working at the same time. Each call keeps
// the reading anchor `transcriptGeometry` measures, wherever it is drawn.

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

const jobId = 'ajob_1';
const renderEvent = (event: AgentEvent, _index: number, blockKey: string) => (
  <EventRow event={event} blockKey={blockKey} />
);

function launch(id: string, description: string, change: Partial<ToolUseEvent> = {}) {
  return {
    kind: 'tool_use',
    tool: 'Agent',
    id,
    detail: description,
    input: { description, subagent_type: 'code-reviewer', prompt: `${description}.` },
    resultState: 'waiting',
    ...change,
  } satisfies ToolUseEvent;
}

function child(parentToolUseId: string, file: string, sourceEventId: number): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Read',
    detail: file,
    input: { file_path: file },
    output: ['contents'],
    resultState: 'received',
    parentToolUseId,
    sourceEventId,
  };
}

/** Two subagents working at once, then the main agent's own call. */
const turn: AgentEvent[] = [
  { kind: 'thinking', text: 'Review both halves at once.', sourceEventId: 1 },
  launch('be', 'Review the backend', { sourceEventId: 2 }),
  launch('fe', 'Review the frontend', { sourceEventId: 3 }),
  child('be', 'catalog.py', 4),
  child('fe', 'ChatMessages.tsx', 5),
  child('be', 'queries.py', 6),
  child('fe', 'ratchet.json', 7),
  child('be', 'tests.py', 8),
  { ...child('', 'README.md', 9), parentToolUseId: undefined },
];

function draw(events = turn, presentation: TranscriptPresentation = 'standard', completed = false) {
  // As the job page draws its turns: the window and the pane give the overview.
  return render(
    <EventList
      {...{ events, jobId, renderEvent, presentation, completed }}
      showActivityDetails={false}
    />,
  );
}

function subagent(name: string): HTMLElement {
  return screen.getByRole('group', { name: `Subagent: ${name}` });
}

/** The anchors of the calls a run draws, in order, folded or not. */
function runAnchors(container: HTMLElement): string[] {
  const run = within(container).getByRole('list', { name: 'Tool calls' });
  return [...run.querySelectorAll<HTMLElement>('[data-block-key]')].map(
    (node) => node.dataset.blockKey!,
  );
}

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("a subagent's calls in the main conversation", () => {
  it('are drawn under the call that started their subagent, in the order recorded', () => {
    draw();

    const backend = subagent('Review the backend');
    const frontend = subagent('Review the frontend');
    expect(runAnchors(backend)).toEqual(['ajob_1:e4', 'ajob_1:e6', 'ajob_1:e8']);
    expect(runAnchors(frontend)).toEqual(['ajob_1:e5', 'ajob_1:e7']);
    // The call that started each is its heading, which carries its anchor.
    expect(backend.querySelector('[data-block-key]')).toHaveAttribute(
      'data-block-key',
      'ajob_1:e2',
    );
    expect(within(backend).getByText('Review the backend')).toBeVisible();
    expect(within(backend).getByText('code-reviewer')).toBeVisible();
    expect(within(backend).getByText('3 calls')).toBeVisible();
    expect(within(frontend).getByText('2 calls')).toBeVisible();
    // Under their subagent, the calls need no word saying whose they are.
    expect(screen.queryByText('Subagent tool')).not.toBeInTheDocument();
    // The main agent's own call is drawn on its own, after both subagents.
    const runs = screen.getAllByRole('list', { name: 'Tool calls' });
    expect(runs).toHaveLength(3);
    expect(backend).not.toContainElement(runs[2]);
    expect(frontend).not.toContainElement(runs[2]);
    expect(runs[2].querySelector('[data-block-key]')).toHaveAttribute(
      'data-block-key',
      'ajob_1:e9',
    );
    expect(
      backend.compareDocumentPosition(frontend) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    // Every event keeps exactly one reading anchor.
    for (const id of [1, 2, 3, 4, 5, 6, 7, 8, 9]) {
      expect(document.querySelectorAll(`[data-block-key="ajob_1:e${id}"]`)).toHaveLength(1);
    }
  });

  it("fold a long subagent's calls to its latest two, as any run of calls", () => {
    const events = [
      launch('be', 'Review the backend', { sourceEventId: 1 }),
      ...[2, 3, 4, 5, 6].map((id) => child('be', `file ${id}`, id)),
    ];
    draw(events);

    const backend = subagent('Review the backend');
    expect(within(backend).getByRole('button', { name: '+3 more' })).toBeVisible();
    expect(runAnchors(backend)).toEqual([2, 3, 4, 5, 6].map((id) => `ajob_1:e${id}`));
    fireEvent.click(within(backend).getByRole('button', { name: 'Show tool calls' }));
    expect(within(backend).getAllByText(/· Call \d$/)).toHaveLength(5);
  });

  it('leave a start whose subagent made none here a chip among the calls around it', () => {
    // As while the subagent pane beside Chat shows the subagent's calls.
    draw([
      launch('be', 'Review the backend', { sourceEventId: 1 }),
      { ...child('', 'README.md', 2), parentToolUseId: undefined },
    ]);

    expect(screen.queryByRole('group', { name: /^Subagent:/ })).not.toBeInTheDocument();
    const chips = within(screen.getByRole('list', { name: 'Tool calls' })).getAllByRole('listitem');
    expect(chips.map((chip) => chip.dataset.blockKey)).toEqual(['ajob_1:e1', 'ajob_1:e2']);
    expect(chips[0].querySelector('svg')).toHaveAttribute('data-tool-kind', 'subagent');
  });

  it("show the subagent's recorded state, or how its start ended when none is recorded", () => {
    draw([
      launch('be', 'Review the backend', {
        sourceEventId: 1,
        resultState: 'received',
        output: ['No issues found.'],
      }),
      child('be', 'catalog.py', 2),
      launch('fe', 'Review the frontend', { sourceEventId: 3 }),
      child('fe', 'ChatMessages.tsx', 4),
      launch('docs', 'Check the docs', {
        sourceEventId: 5,
        resultState: 'failed',
        outputIsError: true,
        output: ['Agent type general-purpose is not available.'],
      }),
      child('docs', 'web-app.md', 6),
      // Whether this result was the start's is unknown, so it records no state.
      launch('plan', 'Plan the fix', { sourceEventId: 7, resultState: 'unknown' }),
      child('plan', 'plan.md', 8),
    ]);

    expect(within(subagent('Review the backend')).getByText('Completed')).toBeVisible();
    expect(within(subagent('Review the frontend')).getByText('Running')).toBeVisible();
    expect(within(subagent('Check the docs')).getByText('Failed')).toBeVisible();
    const plan = subagent('Plan the fix');
    expect(within(plan).getByText('Pairing unknown')).toBeVisible();
    expect(plan.querySelector('[data-outcome]')).toHaveAttribute('data-outcome', 'unknown');
  });

  it('switch to the subagent and inspect the call that started it', () => {
    const open = vi.fn();
    const inspect = vi.fn();
    render(
      <SubagentLinks.Provider
        value={(_job, event) =>
          event.id === 'be'
            ? { activity: { description: 'Review the backend', title: 'Delegate task' }, open }
            : undefined
        }
      >
        <EventList
          events={turn}
          jobId={jobId}
          renderEvent={renderEvent}
          onInspectEvent={inspect}
          showActivityDetails={false}
        />
      </SubagentLinks.Provider>,
    );

    const backend = subagent('Review the backend');
    fireEvent.click(
      within(backend).getByRole('button', { name: 'Switch to subagent: Review the backend' }),
    );
    expect(open).toHaveBeenCalledTimes(1);
    fireEvent.click(
      within(backend).getByRole('button', { name: 'Inspect Agent: Review the backend' }),
    );
    expect(inspect).toHaveBeenCalledWith(turn[1], jobId);
    fireEvent.click(within(backend).getByRole('button', { name: 'Inspect Read: tests.py' }));
    expect(inspect).toHaveBeenCalledWith(turn[7], jobId);
  });

  it('draw the starting call as its card in Detailed, with the calls under it', () => {
    draw(turn, 'detailed');

    const backend = subagent('Review the backend');
    const card = within(backend).getByRole('region', { name: 'Subagent activity' });
    expect(card).toHaveAttribute('data-block-key', 'ajob_1:e2');
    expect(runAnchors(backend)).toEqual(['ajob_1:e4', 'ajob_1:e6', 'ajob_1:e8']);
    expect(card.compareDocumentPosition(within(backend).getByRole('list')) & 4).toBeTruthy();
  });

  it('fold with the rest of a completed turn in Compact, counting every call', () => {
    const done = turn.map((event) =>
      event.kind === 'tool_use' && !event.parentToolUseId
        ? { ...event, resultState: 'received' as const, output: ['Done.'] }
        : event,
    );
    draw(done, 'compact', true);

    fireEvent.click(screen.getByRole('button', { name: 'Show process (9)' }));
    expect(runAnchors(subagent('Review the backend'))).toEqual([
      'ajob_1:e4',
      'ajob_1:e6',
      'ajob_1:e8',
    ]);
    expect(document.querySelectorAll('[data-block-key]')).toHaveLength(9);
  });
});

describe("a subagent's calls in Chinese", () => {
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  it('names the subagent and counts its calls in Chinese', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <EventList
          events={turn}
          jobId={jobId}
          renderEvent={renderEvent}
          showActivityDetails={false}
        />
      </LocaleProvider>,
    );

    const backend = screen.getByRole('group', { name: '子 Agent：Review the backend' });
    expect(within(backend).getByText('3 次调用')).toBeVisible();
  });
});
