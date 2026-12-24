// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { toDisplayJob } from '../../adapt/jobAdapter';
import type { LiveTool } from '../../trajectory/agentLiveStatus';
import type { AgentEvent, ToolUseEvent } from '../../types';
import { subagentLaunches } from '../activityOverview';
import { eventBlockKey } from '../conversationTurnNavigation';
import { SubagentLinks } from '../SubagentSwitch';
import { RowDisclosureProvider } from './rowDisclosure';
import type { StepRowProps } from './StepRow';
import { SubagentStep, type SubagentStepProps } from './SubagentStep';
import type { SubagentChatRow } from './types';

// The subagent's own calls are `StepRow`'s to draw; here each says only what it was given.
vi.mock('./StepRow', () => ({
  StepRow: ({ row, openByDefault, liveTool }: StepRowProps) => (
    <div
      data-testid="step"
      data-block-key={row.anchors[0]}
      data-open={openByDefault}
      data-live={liveTool !== undefined}
    >
      {row.calls[0].event.detail}
    </div>
  ),
}));

const jobId = 'ajob_1';

function launch(change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Agent',
    id: 'be',
    detail: 'Review the backend',
    input: {
      description: 'Review the backend',
      subagent_type: 'code-reviewer',
      model: 'haiku',
      prompt: 'Read every query.',
    },
    resultState: 'received',
    output: ['## Review\n\n- No issues.'],
    durationMs: 125_000,
    sourceEventId: 1,
    ...change,
  };
}

function child(file: string, sourceEventId: number, change: Partial<ToolUseEvent> = {}) {
  return {
    kind: 'tool_use',
    tool: 'Read',
    id: file,
    detail: file,
    input: { file_path: file },
    output: ['contents'],
    resultState: 'received',
    parentToolUseId: 'be',
    sourceEventId,
    ...change,
  } satisfies ToolUseEvent;
}

/** The first starting call of `events` and its subagent's calls, as the transcript's row. */
function rowOf(events: AgentEvent[]): SubagentChatRow {
  const [index, { calls, agent }] = [...subagentLaunches(events)][0];
  const callAt = (at: number) => ({
    event: events[at] as ToolUseEvent,
    blockKey: eventBlockKey(jobId, events[at], at),
  });
  const call = callAt(index);
  const steps = calls.map(callAt).map((step) => ({
    kind: 'step' as const,
    key: step.blockKey,
    anchors: [step.blockKey],
    calls: [step],
  }));
  return { kind: 'subagent', key: call.blockKey, anchors: [call.blockKey], call, agent, steps };
}

function draw(events: AgentEvent[], props: Partial<SubagentStepProps> = {}) {
  return render(
    <SubagentStep row={rowOf(events)} openByDefault={false} {...{ jobId }} {...props} />,
  );
}

function toggle(): HTMLElement {
  return screen.getAllByRole('button').find((button) => button.hasAttribute('aria-expanded'))!;
}

function anchors(): string[] {
  return [...document.querySelectorAll<HTMLElement>('[data-block-key]')].map(
    (node) => node.dataset.blockKey!,
  );
}

function icon(): Element | null {
  return toggle().querySelector('[data-tool-kind="subagent"]');
}

let nextEvent = 0;
function record(event_type: string, payload: Record<string, unknown>): AgentThreadEventApi {
  nextEvent += 1;
  return {
    id: nextEvent,
    job_id: jobId,
    attempt_id: 1,
    seq: nextEvent,
    event_type,
    payload,
    created_at: null,
  } as AgentThreadEventApi;
}

function recorded(events: AgentThreadEventApi[]): AgentEvent[] {
  return toDisplayJob({ ...RUNNING_JOB, id: jobId, state: 'succeeded' }, { events }).events;
}

afterEach(() => {
  cleanup();
  nextEvent = 0;
});

describe("a Claude Code subagent's row", () => {
  it('says its task, type, calls, state and time on one closed row', () => {
    draw([launch(), child('catalog.py', 2), child('queries.py', 3)]);

    expect(screen.getByRole('group', { name: 'Subagent: Review the backend' })).toBeVisible();
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(toggle()).toHaveAccessibleName(
      'Review the backend code-reviewer 2 calls Completed 2m 5s',
    );
    expect(toggle()).toHaveAttribute('title', 'Agent: Review the backend · Result received');
    expect(icon()!.getAttribute('class')).toContain('text-violet-600');
    expect(toggle().querySelector('[data-running]')).toBeNull();
    // Nothing of what it opens is drawn yet.
    expect(document.getElementById(toggle().getAttribute('aria-controls')!)).toBeEmptyDOMElement();
  });

  it('opens on its instructions, its answer and its calls, in that order', () => {
    draw([launch(), child('catalog.py', 2), child('queries.py', 3)]);
    fireEvent.click(toggle());

    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    const body = document.getElementById(toggle().getAttribute('aria-controls')!)!;
    expect(body).toBeVisible();
    expect(body).toHaveAccessibleName('Details of Review the backend');
    expect(within(body).getByText('haiku')).toBeVisible();
    const instructions = within(body).getByText('Read every query.');
    const reply = within(body).getByRole('region', { name: 'Subagent reply' });
    expect(within(reply).getByRole('listitem')).toHaveTextContent('No issues.');
    const steps = within(body).getAllByTestId('step');
    expect(steps.map((step) => step.textContent)).toEqual(['catalog.py', 'queries.py']);
    expect(instructions.compareDocumentPosition(reply) & 4).toBeTruthy();
    expect(reply.compareDocumentPosition(steps[0]) & 4).toBeTruthy();
    // The row has said its description and state.
    expect(within(body).queryByText('Review the backend')).not.toBeInTheDocument();
    expect(within(body).queryByText('Completed')).not.toBeInTheDocument();
  });

  it('keeps every reading anchor once, closed and open', () => {
    const events = [launch(), child('catalog.py', 2), child('queries.py', 3)];
    const row = rowOf(events);
    // Whether or not the row's own list names its subagent's calls.
    for (const listed of [row.anchors, [...row.anchors, 'ajob_1:e2', 'ajob_1:e3']]) {
      render(
        <SubagentStep row={{ ...row, anchors: listed }} openByDefault={false} jobId={jobId} />,
      );
      expect(anchors()).toEqual(['ajob_1:e1', 'ajob_1:e2', 'ajob_1:e3']);
      fireEvent.click(toggle());
      expect(anchors()).toEqual(['ajob_1:e1', 'ajob_1:e2', 'ajob_1:e3']);
      cleanup();
    }
  });

  it('follows the level until the reader opens or closes it', () => {
    const row = rowOf([launch(), child('catalog.py', 2)]);
    const at = (openByDefault: boolean) => (
      <RowDisclosureProvider>
        <SubagentStep {...{ row, openByDefault, jobId }} />
      </RowDisclosureProvider>
    );
    const { rerender } = render(at(true));
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('step')).toHaveAttribute('data-open', 'true');
    rerender(at(false));
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');

    fireEvent.click(toggle());
    expect(screen.getByTestId('step')).toHaveAttribute('data-open', 'false');
    fireEvent.click(toggle());
    rerender(at(true));
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
  });

  it('is a whole row, with no word of calls, when Chat has none of its calls', () => {
    draw([launch()], { openByDefault: true });

    expect(toggle()).toHaveAccessibleName('Review the backend code-reviewer Completed 2m 5s');
    expect(screen.getByText('Read every query.')).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Tool calls' })).not.toBeInTheDocument();
  });

  it('pulses and counts the time while it runs', () => {
    const at = new Date(Date.now() - 65_000).toISOString();
    const running = launch({
      resultState: 'waiting',
      output: undefined,
      durationMs: undefined,
      at,
    });
    const live: LiveTool = { call: child('queries.py', 3) };
    draw([running, child('catalog.py', 2), child('queries.py', 3, { resultState: 'waiting' })], {
      openByDefault: true,
      liveTool: live,
    });

    expect(toggle().querySelector('[data-running]')).toBeInTheDocument();
    expect(icon()).toBeNull();
    expect(within(toggle()).getByText('Running')).toBeVisible();
    expect(within(toggle()).getByRole('timer')).toHaveTextContent(/^1m \ds$/);
    expect(screen.getByText('Waiting for the agent’s reply…')).toBeVisible();
    // The running call is given to its own row alone.
    expect(screen.getAllByTestId('step').map((step) => step.dataset.live)).toEqual([
      'false',
      'true',
    ]);
  });

  it('is red with its reason only when it failed', () => {
    const failed = launch({
      resultState: 'failed',
      outputIsError: true,
      output: ['Agent type code-reviewer is not available.\nUse another.'],
      durationMs: undefined,
    });
    draw([failed]);

    expect(within(toggle()).getByText('Failed')).toBeVisible();
    expect(within(toggle()).getByText('Agent type code-reviewer is not available.')).toHaveClass(
      'text-status-error',
    );
    expect(icon()!.getAttribute('class')).toContain('text-status-error');
    fireEvent.click(toggle());
    expect(screen.getByRole('region', { name: 'Subagent reply' })).toHaveTextContent(
      'Use another.',
    );
  });

  it.each([
    [{ resultState: 'cancelled', outputIsError: true, stoppedByOwner: true }, 'Stopped by you'],
    [{ resultState: 'cancelled', outputIsError: true }, 'Cancelled'],
    [{ resultState: 'skipped' }, 'Skipped'],
    [{ resultState: 'unknown' }, 'Pairing unknown'],
  ] satisfies [Partial<ToolUseEvent>, string][])(
    'says %o as “%s”, without red',
    (change, words) => {
      draw([launch({ ...change, output: ['A notice written for the model.'] })]);

      expect(within(toggle()).getByText(words)).toBeVisible();
      expect(within(toggle()).queryByText('Completed')).not.toBeInTheDocument();
      expect(toggle().querySelector('.text-status-error')).toBeNull();
    },
  );

  it('says a background start is one, and its end once recorded', () => {
    const background = launch({
      input: {
        description: 'Review the backend',
        prompt: 'Read every query.',
        run_in_background: true,
      },
      output: ['Async agent launched successfully.'],
      durationMs: 2_000,
    });
    draw([background]);
    // The time is the start's, not the subagent's.
    expect(toggle()).toHaveAccessibleName('Review the backend Started in the background');
    expect(toggle().querySelector('[data-running]')).toBeNull();
    fireEvent.click(toggle());
    expect(screen.getByText('Background requested')).toBeVisible();
    expect(screen.getByText(/^Started in the background, so/)).toBeVisible();
    cleanup();

    draw([{ ...background, backgroundEnd: 'completed' }]);
    expect(toggle()).toHaveAccessibleName('Review the backend Completed');
  });

  it('opens its conversation and its call from outside the toggle', () => {
    const open = vi.fn();
    const inspect = vi.fn();
    const event = launch();
    render(
      <SubagentLinks.Provider
        value={() => ({
          activity: { description: 'Review the backend', title: 'Delegate task' },
          open,
        })}
      >
        <SubagentStep row={rowOf([event])} openByDefault jobId={jobId} onInspectEvent={inspect} />
      </SubagentLinks.Provider>,
    );

    const link = screen.getByRole('button', { name: 'Switch to subagent: Review the backend' });
    expect(toggle()).not.toContainElement(link);
    fireEvent.click(link);
    expect(open).toHaveBeenCalledTimes(1);
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Open in Trajectory' }));
    expect(inspect).toHaveBeenCalledWith(event, jobId);
  });

  it('follows the state a later event records, though its own call is unchanged', () => {
    const event = launch({ tool: 'spawn_agent', output: ['{"agent_id":"be"}'] });
    const { rerender } = draw([event]);
    const wait: ToolUseEvent = {
      kind: 'tool_use',
      tool: 'wait',
      detail: '',
      input: { ids: ['be'] },
      output: ['{"status":{"be":{"completed":"Done."}}}'],
      resultState: 'received',
      sourceEventId: 2,
    };
    expect(within(toggle()).queryByText('Completed')).not.toBeInTheDocument();
    rerender(<SubagentStep row={rowOf([event, wait])} openByDefault={false} jobId={jobId} />);
    expect(within(toggle()).getByText('Completed')).toBeVisible();
  });
});

describe("a Codex subagent's row", () => {
  function collab(method: string, item: Record<string, unknown>) {
    return record('raw', {
      protocol: 'codex-app-server',
      notification: {
        method,
        params: {
          threadId: 'main',
          turnId: 'turn',
          item: { type: 'collabAgentToolCall', ...item },
        },
      },
    });
  }
  const spawn = {
    id: 'call-spawn',
    tool: 'spawnAgent',
    prompt: 'Review the change.',
    receiverThreadIds: ['worker'],
  };
  const wait = { id: 'call-wait', tool: 'wait', receiverThreadIds: ['worker'] };
  const started = () => [
    collab('item/started', { ...spawn, status: 'inProgress' }),
    collab('item/completed', {
      ...spawn,
      status: 'completed',
      agentsStates: { worker: { status: 'running', message: null } },
    }),
  ];
  const waited = (state: Record<string, unknown>) => [
    ...started(),
    collab('item/started', { ...wait, status: 'inProgress' }),
    collab('item/completed', { ...wait, status: 'completed', agentsStates: { worker: state } }),
  ];

  it('shows the state and the answer its wait call returned, once', () => {
    draw(recorded(waited({ status: 'completed', message: '**No issues** found.' })), {
      openByDefault: true,
    });

    expect(within(toggle()).getByText('Start subagent')).toBeVisible();
    expect(within(toggle()).getByText('Completed')).toBeVisible();
    expect(screen.getByText('Review the change.')).toBeInTheDocument();
    expect(screen.getByText('Agent: worker')).toBeVisible();
    expect(screen.getAllByText('No issues')).toHaveLength(1);
  });

  it('is red with the error its wait call returned', () => {
    draw(recorded(waited({ status: 'errored', message: 'Out of context.' })));

    expect(within(toggle()).getByText('Errored')).toBeVisible();
    expect(within(toggle()).getByText('Out of context.')).toHaveClass('text-status-error');
  });

  it('says a state recorded as running without claiming to follow it', () => {
    draw(recorded(started()));

    expect(within(toggle()).getByText('Running')).toBeVisible();
    expect(toggle().querySelector('[data-running]')).toBeNull();
  });

  it('gives the error of a start that failed', () => {
    draw(
      recorded([
        record('tool_use', {
          id: 'spawn',
          name: 'spawn_agent',
          input: { task_name: 'Review', message: 'Review the change.' },
        }),
        record('tool_result', {
          tool_use_id: 'spawn',
          is_error: true,
          content: 'agent thread limit reached',
        }),
      ]),
    );

    expect(toggle()).toHaveAccessibleName('Review Failed agent thread limit reached');
    fireEvent.click(toggle());
    expect(screen.getByRole('region', { name: 'Subagent reply' })).toHaveTextContent(
      'agent thread limit reached',
    );
  });
});

describe("an OpenCode subagent's row", () => {
  function task(content: string) {
    return recorded([
      record('tool_use', {
        id: 'call-task',
        name: 'task',
        input: { description: 'Review the change', prompt: 'Review.', subagent_type: 'general' },
      }),
      record('tool_result', { tool_use_id: 'call-task', is_error: false, content }),
    ]);
  }

  it('reads the answer out of its envelope', () => {
    draw(
      task(
        '<task id="ses_child" state="completed">\n<task_result>\n- No issues.\n</task_result>\n</task>',
      ),
      { openByDefault: true },
    );

    expect(toggle()).toHaveAccessibleName('Review the change general Completed');
    const reply = screen.getByRole('region', { name: 'Subagent reply' });
    expect(within(reply).getByRole('listitem')).toHaveTextContent('No issues.');
    expect(reply).not.toHaveTextContent('task_result');
  });

  it('is red when the envelope records an error, though the call returned', () => {
    draw(
      task(
        '<task id="ses_child" state="error">\n<task_error>\nThe model refused.\n</task_error>\n</task>',
      ),
    );

    expect(within(toggle()).getByText('Failed')).toBeVisible();
    expect(within(toggle()).getByText('The model refused.')).toHaveClass('text-status-error');
  });
});
