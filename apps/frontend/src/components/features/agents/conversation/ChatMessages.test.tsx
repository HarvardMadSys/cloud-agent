// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  anchorCount,
  stepResult,
  stepRow,
  stepTitles,
  stepToggle,
  workLine,
} from '@/test/chatSteps';
import { EventList, EventRow, HistoryTurn } from './ChatMessages';
import { RowDisclosureProvider } from './steps/rowDisclosure';
import { ThreadTurn } from './ThreadTurn';
import type { AgentEvent, AgentThreadMessage, GoalTurn, ToolUseEvent } from '../types';
import type { TranscriptPresentation } from './transcriptPresentation';

const ROUND: AgentThreadMessage = {
  id: 1,
  role: 'user',
  content: 'Continue working toward the goal.',
  jobId: 'ajob_2',
};

function round(goalTurn: GoalTurn) {
  return render(<ThreadTurn message={ROUND} goalTurn={goalTurn} />);
}

afterEach(cleanup);

function expectBefore(first: Element, second: Element) {
  expect(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
}

describe('per-message actions', () => {
  it.each([
    { role: 'assistant' as const, label: 'Fork from here' },
    { role: 'user' as const, label: 'Edit & rewind' },
  ])('keeps the $label action keyboard reachable and respects busy state', ({ role, label }) => {
    const onAction = vi.fn();
    const message = { ...ROUND, role, content: 'Review this message.' };
    const props = role === 'assistant' ? { onFork: onAction } : { onRewind: onAction };
    const { rerender } = render(<ThreadTurn message={message} {...props} />);

    const action = screen.getByRole('button', { name: label });
    action.focus();
    expect(action).toHaveFocus();
    fireEvent.click(action);
    expect(onAction).toHaveBeenCalledTimes(1);

    // While a fork is being created the action stays focusable, unavailable,
    // and says why.
    rerender(<ThreadTurn message={message} {...props} busy />);
    const waiting = screen.getByRole('button', { name: label });
    expect(waiting).toHaveAttribute('aria-disabled', 'true');
    expect(waiting).toHaveAccessibleDescription('A fork is being created. Wait for it to finish.');
    waiting.focus();
    expect(waiting).toHaveFocus();
    fireEvent.click(waiting);
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeEnabled();
  });
});

describe('copying a message', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it.each(['user', 'assistant'] as const)(
    'is confirmed on the control for a %s message, and by a toast only when it fails',
    async (role) => {
      const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error());
      vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
      const success = vi.spyOn(toast, 'success');
      const error = vi.spyOn(toast, 'error').mockReturnValue('id');
      // Only the last message of a turn that has ended has Copy.
      render(<ThreadTurn endsTurn message={{ ...ROUND, role, content: 'Copy this.' }} />);
      const copy = screen.getByRole('button', { name: 'Copy message' });

      fireEvent.click(copy);
      await waitFor(() => expect(copy.querySelector('[data-copied]')).not.toBeNull());
      expect(await screen.findByText('Message copied')).toHaveAttribute('role', 'status');
      expect(success).not.toHaveBeenCalled();

      fireEvent.click(copy);
      await waitFor(() => expect(error).toHaveBeenCalledWith('Could not copy the message'));
      expect(writeText).toHaveBeenCalledWith('Copy this.');
    },
  );
});

describe('an automatic round', () => {
  it('is a system marker, not a message somebody sent, and says nothing when it reliably made no report', () => {
    round({ round: 3, reportParse: 'absent' });
    expect(screen.getByText('Goal round 3 · automatic')).toBeInTheDocument();
    // Nobody typed the generated body, so it gets no user bubble and none of a bubble's actions.
    expect(screen.getByText(ROUND.content).closest('details')).not.toBeNull();
    expect(screen.queryByRole('button', { name: 'Copy message' })).not.toBeInTheDocument();
    expect(screen.queryByText('complete')).not.toBeInTheDocument();
    expect(screen.queryByText('needs input')).not.toBeInTheDocument();
    expect(screen.queryByText(/could not be read/)).not.toBeInTheDocument();
  });

  it('shows the reason a valid report carried', () => {
    round({
      round: 3,
      reportParse: 'valid',
      reportOutcome: 'needs_input',
      reportDetail: 'which environment should this deploy to?',
    });
    expect(screen.getByText('needs input')).toBeInTheDocument();
    // On the note's line, which cuts it, and whole inside.
    const [line, whole] = screen.getAllByText('which environment should this deploy to?');
    expect(line.closest('summary')).not.toBeNull();
    expect(whole.closest('summary')).toBeNull();
  });

  it('opens to the evidence of its report, which its reply is shown without', () => {
    round({ round: 3, reportParse: 'valid', evidence: ['cat hello.txt: hello'] });
    expect(screen.getByText('cat hello.txt: hello').closest('details')).not.toBeNull();
    expect(screen.getByText('What the agent reported')).toBeInTheDocument();
  });

  it('leaves a message its owner sent into it a message', () => {
    render(<ThreadTurn message={{ ...ROUND, midTurn: true }} goalTurn={{ round: 3 }} />);
    expect(screen.queryByText(/Goal round/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeInTheDocument();
  });

  it.each(['invalid'] as const)(
    'says a %s report could not be read, and never that it completed',
    (reportParse) => {
      round({
        round: 4,
        reportParse,
        reportDetail: 'the final message was truncated',
      });
      expect(screen.getByText('the report could not be read')).toBeInTheDocument();
      expect(screen.queryByText('complete')).not.toBeInTheDocument();
    },
  );
});

describe("a first run's milestones", () => {
  it('say what they mean on the first turn of an owner’s first conversation', () => {
    render(
      <EventRow
        event={{ kind: 'lifecycle', text: 'workspace_preparing' }}
        blockKey="ajob_1:event:2"
        firstRun
      />,
    );

    const label = screen.getByText('Preparing workspace');
    expect(screen.getByText(/Creating an isolated sandbox for this task/)).toBeInTheDocument();
    // The explanation belongs to the row, which keeps its place for navigation.
    expect(label.closest('[data-block-key="ajob_1:event:2"]')).toHaveTextContent(
      /Creating an isolated sandbox/,
    );
  });

  it('say a temporary workspace starts empty instead of being cloned', () => {
    render(
      <EventRow event={{ kind: 'lifecycle', text: 'workspace_created' }} blockKey="k" firstRun />,
    );

    expect(screen.getByText('Empty workspace ready')).toBeInTheDocument();
    expect(screen.getByText(/starts from an empty folder/)).toBeInTheDocument();
    expect(screen.queryByText(/cloned into the sandbox/)).not.toBeInTheDocument();
  });

  it('are left plain on every other turn', () => {
    render(<EventRow event={{ kind: 'lifecycle', text: 'workspace_preparing' }} />);

    expect(screen.getByText('Preparing workspace')).toBeInTheDocument();
    expect(screen.queryByText(/Creating an isolated sandbox/)).not.toBeInTheDocument();
  });
});

describe('a message sent into a running turn', () => {
  it('reads as the owner speaking, where it arrived', () => {
    render(
      <EventRow
        event={{ kind: 'user_message', text: 'also check the docs', sourceEventId: 5 }}
        blockKey="ajob_1:event:5"
      />,
    );

    const bubble = screen.getByText('also check the docs');
    expect(bubble.closest('[data-block-key="ajob_1:event:5"]')).not.toBeNull();
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeInTheDocument();
  });
});

describe('what the agent did, at each level', () => {
  const jobId = 'ajob_1';
  const thought = (sourceEventId: number, text: string): AgentEvent => ({
    kind: 'thinking',
    text,
    attemptNo: 1,
    sourceEventId,
  });
  const call = (sourceEventId: number, change: Partial<ToolUseEvent>): ToolUseEvent => ({
    kind: 'tool_use',
    tool: 'Bash',
    detail: 'npm test',
    input: { command: 'npm test' },
    output: ['All tests passed'],
    resultState: 'received',
    attemptNo: 1,
    sourceEventId,
    ...change,
  });
  const read = (sourceEventId: number, path: string, output = ['Text']) =>
    call(sourceEventId, { tool: 'Read', detail: path, input: { file_path: path }, output });
  const WORK: AgentEvent[] = [
    thought(1, 'Inspect the project.'),
    read(2, 'README.md', ['Project overview']),
    thought(3, 'Check the implementation.'),
    read(4, 'src/router.ts', ['Router implementation']),
    call(5, {}),
    thought(6, 'Prepare the answer.'),
    { kind: 'message', text: 'The change is ready.', attemptNo: 1, sourceEventId: 7 },
  ];
  const STEPS = ['Read README.md', 'Read router.ts', 'Run npm test'];
  const expectEveryAnchorOnce = (events: AgentEvent[]) => {
    for (const { sourceEventId } of events) {
      expect(anchorCount(`${jobId}:e${sourceEventId}`), `event ${sourceEventId}`).toBe(1);
    }
  };

  it('is a row per step in Standard, reasoning only in Detailed, and one line in Compact', () => {
    const props = { events: WORK, jobId, completed: true };
    const { rerender } = render(<EventList {...props} />);
    expect(stepTitles()).toEqual(STEPS);
    for (const title of STEPS) expect(stepToggle(title)).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByLabelText('Agent reasoning')).not.toBeInTheDocument();
    expect(screen.queryByText('Project overview')).not.toBeInTheDocument();
    expectEveryAnchorOnce(WORK);

    rerender(<EventList {...props} presentation="detailed" />);
    expect(stepTitles()).toEqual(STEPS);
    for (const title of STEPS) expect(stepToggle(title)).toHaveAttribute('aria-expanded', 'true');
    const reasoning = screen.getAllByLabelText('Agent reasoning', { selector: 'details' });
    expect(reasoning).toHaveLength(3);
    expectBefore(reasoning[0], stepRow(STEPS[0]));
    expectBefore(stepRow(STEPS[0]), reasoning[1]);
    expectBefore(reasoning[1], stepRow(STEPS[1]));
    expectBefore(stepRow(STEPS[2]), reasoning[2]);
    expect(screen.getByText('Project overview')).toBeVisible();
    expectEveryAnchorOnce(WORK);

    rerender(<EventList {...props} presentation="compact" />);
    expect(workLine('3 steps')).toHaveAttribute('aria-expanded', 'false');
    expect(stepTitles()).toEqual([]);
    expectBefore(workLine('3 steps'), screen.getByText('The change is ready.'));
    expectEveryAnchorOnce(WORK);

    // Opened, the line is Standard's rows.
    fireEvent.click(workLine('3 steps'));
    expect(stepTitles()).toEqual(STEPS);
    expect(stepToggle(STEPS[0])).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByLabelText('Agent reasoning')).not.toBeInTheDocument();
    expectEveryAnchorOnce(WORK);
  });

  it('draws the answer in the same place at every level', () => {
    const props = { events: WORK, jobId, completed: true };
    const { rerender } = render(<EventList {...props} />);
    const answer = document.querySelector(`[data-block-key="${jobId}:e7"]`);
    for (const presentation of ['detailed', 'compact', 'standard'] as const) {
      rerender(<EventList {...props} presentation={presentation} />);
      expect(document.querySelector(`[data-block-key="${jobId}:e7"]`)).toBe(answer);
    }
  });

  it('keeps what the reader opened through every level and a folded line', () => {
    const list = (presentation: TranscriptPresentation) => (
      <RowDisclosureProvider>
        <EventList events={WORK} jobId={jobId} completed presentation={presentation} />
      </RowDisclosureProvider>
    );
    const { rerender } = render(list('standard'));
    fireEvent.click(stepToggle('Read README.md'));
    rerender(list('detailed'));
    fireEvent.click(stepToggle('Run npm test'));

    rerender(list('compact'));
    fireEvent.click(workLine('3 steps'));
    fireEvent.click(workLine('3 steps'));
    expect(stepTitles()).toEqual([]);
    fireEvent.click(workLine('3 steps'));
    const open = () => STEPS.map((title) => stepToggle(title).getAttribute('aria-expanded'));
    expect(open()).toEqual(['true', 'false', 'false']);
    // Only the row nobody touched follows the level.
    rerender(list('detailed'));
    expect(open()).toEqual(['true', 'true', 'false']);
  });

  it('opens the step of any row in Trajectory', () => {
    const inspect = vi.fn();
    render(
      <EventList events={WORK} jobId={jobId} presentation="detailed" onInspectEvent={inspect} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Open in Trajectory: Read router.ts' }));
    expect(inspect).toHaveBeenCalledWith(WORK[3], jobId);
  });

  it('keeps open rows open, and in place, while the turn streams', () => {
    const running = call(4, { output: undefined, resultState: 'waiting' });
    const draw = (events: AgentEvent[]) => (
      <EventList events={events} jobId={jobId} presentation="detailed" live />
    );
    const { rerender } = render(draw([thought(1, 'Start here.')]));
    const reasoning = screen.getByLabelText('Agent reasoning', { selector: 'details' });
    fireEvent.click(reasoning.querySelector('summary')!);
    expect(reasoning).toHaveAttribute('open');

    // More reasoning joins the line that is open.
    const opening = [thought(1, 'Start here.'), thought(2, 'Then the tests.')];
    rerender(draw([...opening, read(3, 'README.md'), running]));
    expect(screen.getByLabelText('Agent reasoning', { selector: 'details' })).toBe(reasoning);
    expect(reasoning).toHaveAttribute('open');
    expect(within(reasoning).getByText('Then the tests.')).toBeVisible();
    const row = stepRow('Run npm test');
    expect(within(row).getByText(/^Still running\./)).toBeVisible();

    rerender(draw([...opening, read(3, 'README.md'), { ...running, ...call(4, {}) }]));
    expect(stepRow('Run npm test')).toBe(row);
    expect(within(row).queryByText(/^Still running\./)).not.toBeInTheDocument();
    expect(row).toHaveTextContent('All tests passed');
  });

  it('keeps the row of a call whose earlier start backfills', () => {
    const native = { activityKey: '1:delegate', tool: 'spawn_agent', input: { message: 'Review' } };
    const { rerender } = render(<EventList events={[call(20, native)]} jobId={jobId} />);
    const row = document.querySelector(`[data-block-key="${jobId}:activity:1:delegate"]`);
    expect(row).toBeVisible();
    rerender(<EventList events={[call(10, native)]} jobId={jobId} />);
    expect(document.querySelectorAll('[data-block-key]')).toHaveLength(1);
    expect(document.querySelector('[data-block-key]')).toBe(row);
  });

  it('gives messages to `renderEvent` with their place, between the steps around them', () => {
    const events: AgentEvent[] = [
      read(1, 'main.ts'),
      { kind: 'message', text: 'The main file is fine.', attemptNo: 1, sourceEventId: 2 },
      read(3, 'docs.md'),
      { kind: 'user_message', text: 'Check the examples too.', attemptNo: 1, sourceEventId: 4 },
      read(5, 'examples.ts'),
    ];
    const renderEvent = vi.fn((event: AgentEvent, _index: number, blockKey: string) => (
      <EventRow event={event} blockKey={blockKey} />
    ));
    const { rerender } = render(<EventList {...{ events, jobId, renderEvent }} />);
    expect(renderEvent.mock.calls.map(([, index, blockKey]) => [index, blockKey])).toEqual([
      [1, 'ajob_1:e2'],
      [3, 'ajob_1:e4'],
    ]);
    const message = screen.getByText('The main file is fine.');
    expectBefore(stepRow('Read main.ts'), message);
    expectBefore(message, stepRow('Read docs.md'));
    expectBefore(stepRow('Read docs.md'), screen.getByText('Check the examples too.'));

    // Compact folds what the agent said between its steps, never what the owner did.
    rerender(<EventList {...{ events, jobId, renderEvent }} presentation="compact" />);
    expect(
      screen.getAllByRole('button', { name: /^\d steps?$/ }).map((b) => b.textContent),
    ).toEqual(['2 steps', '1 step']);
    expect(screen.getByText('Check the examples too.')).toBeVisible();
    expectEveryAnchorOnce(events);
  });

  it('draws no row for to-dos, and keeps their reading place', () => {
    const plan = { plan: [{ step: 'Review tests', status: 'pending' }] };
    const events = [
      read(1, 'a.ts'),
      call(2, { tool: 'update_plan', input: plan }),
      read(3, 'b.ts'),
    ];
    render(<EventList events={events} jobId={jobId} presentation="detailed" />);
    expect(stepTitles()).toEqual(['Read a.ts', 'Read b.ts']);
    expect(stepRow('Read a.ts')).toContainElement(
      document.querySelector<HTMLElement>(`[data-block-key="${jobId}:e2"]`),
    );
  });

  it('folds failed, stopped and unresolved calls in Compact, and says so in their rows', () => {
    const events: AgentEvent[] = [
      call(1, { resultState: 'failed', outputIsError: true, output: ['Error: boom'] }),
      call(3, { input: { command: 'a' }, resultState: 'cancelled', output: undefined }),
      call(4, { input: { command: 'b' }, resultState: 'unknown', output: undefined }),
      call(5, { input: { command: 'c' }, resultState: 'not_recorded', output: undefined }),
      { kind: 'tool_result', text: 'Nobody asked', isError: false, sourceEventId: 6 },
      { kind: 'user_message', text: 'Please also check accessibility.', sourceEventId: 8 },
      { kind: 'lifecycle', text: 'cancelled_by_owner', sourceEventId: 9 },
      { kind: 'lifecycle', text: 'attempt_superseded', sourceEventId: 10 },
      { kind: 'message', text: 'The change is ready.', sourceEventId: 11 },
    ];
    render(<EventList events={events} jobId={jobId} presentation="compact" />);
    // What the owner said, and why the run stopped, stay out of the line.
    for (const text of ['Please also check accessibility.', 'Stopped by you', 'Run interrupted']) {
      expect(screen.getByText(text)).toBeVisible();
    }
    expectEveryAnchorOnce(events);
    fireEvent.click(workLine('4 steps, 1 failed'));
    expect(stepResult('Run npm test')).toHaveTextContent('Error: boom');
    expect(stepResult('Run a')).toHaveTextContent('Cancelled');
    expect(stepResult('Run b')).toHaveTextContent('Pairing unknown');
    expect(stepResult('Run c')).toHaveTextContent('Result not recorded');
    expect(screen.getByText('Unmatched tool result')).toBeVisible();
    expectEveryAnchorOnce(events);
  });

  it('draws nothing in Compact for work with nothing to say, but its reading places', () => {
    const events: AgentEvent[] = [
      { kind: 'lifecycle', text: 'started', sourceEventId: 1 },
      { kind: 'lifecycle', text: 'workspace_ready', sourceEventId: 2 },
      thought(3, 'A greeting.'),
      { kind: 'message', text: 'Hello.', attemptNo: 1, sourceEventId: 4 },
    ];
    const { container } = render(
      <EventList events={events} jobId={jobId} completed presentation="compact" />,
    );
    expect(container).toHaveTextContent(/^Hello\.$/);
    expect(screen.queryByRole('button', { expanded: false })).not.toBeInTheDocument();
    expectEveryAnchorOnce(events);
  });

  it('draws a stored turn as its level, with its results after its answer', () => {
    render(
      <HistoryTurn
        busy={false}
        presentation="compact"
        results={<div>Recorded changed files</div>}
        onOpenRun={() => undefined}
        turn={{
          key: 'history',
          jobId: 'history',
          displayNo: 1,
          state: 'done',
          messages: [],
          fallbackResponses: [],
          promptCard: 'Check the tests.',
          forkable: true,
          prompt: 'Check the tests.',
          lastResponse: 'The change is ready.',
          isCurrent: false,
          events: WORK,
        }}
      />,
    );
    const turn = document.querySelector<HTMLElement>('[data-turn-key="history"]')!;
    expectBefore(within(turn).getByText('Check the tests.'), workLine('3 steps'));
    expectBefore(workLine('3 steps'), within(turn).getByText('The change is ready.'));
    const outputs = within(turn).getByText('Recorded changed files');
    expectBefore(within(turn).getByText('The change is ready.'), outputs);
    expectBefore(outputs, screen.getByRole('button', { name: 'View execution' }));
  });
});
