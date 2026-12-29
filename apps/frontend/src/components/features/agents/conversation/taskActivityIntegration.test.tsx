// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { stepToggle } from '@/test/chatSteps';
import { attemptLog, call, told } from '@/test/trajectories';
import { turnRows } from '../adapt/turnRows';
import { ToolStepDetails } from '../trajectory/ToolStepDetails';
import { stepsOfTurn } from '../trajectory/turnSteps';
import { ActivityWindow } from './ActivityWindow';
import { buildActivityOverview } from './activityOverview';
import { EventList } from './ChatMessages';
import { DeferredActivityList } from './DeferredActivityList';
import { ToolActivityDetails } from './ToolActivityDetails';

type Told = ReturnType<typeof told>;

beforeAll(() => DeferredActivityList.load());

afterEach(cleanup);

const rowsOf = (...spans: Told[]) => turnRows([attemptLog(spans)]);
const overviewOf = (...spans: Told[]) => buildActivityOverview(rowsOf(...spans));

/** The agents' cards in the window that the turn's count opens. */
function renderCards(...spans: Told[]) {
  render(
    <ActivityWindow
      kind="subagents"
      overview={overviewOf(...spans)}
      turnNo={1}
      attemptNo={1}
      onClose={() => {}}
      onOpenSubagent={() => {}}
    />,
  );
  return screen.getByRole('region', { name: 'Subagents details' });
}

/** The first call as Trajectory's inspector shows it. */
function renderInspector(...spans: Told[]) {
  const [step] = stepsOfTurn({ jobId: 'ajob_1', turnNo: 1, attempts: [attemptLog(spans)] });
  render(<ToolStepDetails step={step} tab="summary" onSelectTab={vi.fn()} />);
}

describe('the to-dos of a turn', () => {
  const TASKS = [
    {
      subject: 'Create notification helper script',
      description: 'Write the notification helper script.',
      status: 'completed',
      label: 'Completed',
    },
    {
      subject: 'Configure global hooks for Stop and Elicitation',
      description: 'Configure the two hooks in the global settings.',
      status: 'in_progress',
      label: 'In progress',
    },
    {
      subject: 'Validate settings JSON and test',
      description: 'Validate the settings file and test notifications.',
      status: 'completed',
      label: 'Completed',
    },
  ];
  const said = (id: number, subject: string) => `Task #${id} created successfully: ${subject}`;

  it.each<[string, (id: number, subject: string) => Partial<Told>]>([
    ['text', (id, subject) => ({ output: said(id, subject) })],
    ['a block of text', (id, subject) => ({ output: [{ type: 'text', text: said(id, subject) }] })],
    [
      'structured output',
      (id, subject) => ({
        output: 'Task created.',
        data: { structured_output: { task: { id: `${id}`, subject } } },
      }),
    ],
  ])('join what created each, answered with %s, to its later updates', (_answer, answerOf) => {
    const creates = TASKS.map(({ subject, description }, index) =>
      call('TaskCreate', { subject, description }, null, answerOf(index + 1, subject)),
    );
    const updates = TASKS.map(({ status }, index) =>
      call('TaskUpdate', { taskId: `${index + 1}`, status }, `Updated task #${index + 1} status`),
    );
    const { taskActivity } = overviewOf(...creates, ...updates);

    expect(taskActivity?.tasks).toHaveLength(3);
    render(<ToolActivityDetails activity={taskActivity!} />);
    expect(screen.getByText('2 of 3 marked completed')).toBeInTheDocument();
    const rows = screen.getAllByRole('listitem');
    expect(rows).toHaveLength(3);
    TASKS.forEach(({ subject, description, label }, index) => {
      const row = within(rows[index]);
      expect(row.getByText(`#${index + 1}`)).toBeInTheDocument();
      expect(row.getByText(subject)).toBeInTheDocument();
      expect(row.getByText(label)).toBeInTheDocument();
      expect(row.getByText(description).closest('details')).not.toHaveAttribute('open');
    });
    expect(screen.queryByText(/^Task #\d+$/)).not.toBeInTheDocument();
    expect(screen.queryByText('Status not recorded')).not.toBeInTheDocument();
  });

  it('keep one entry for a task whose creation returns after it was shown', () => {
    const [{ subject, description }] = TASKS;
    const create = call('TaskCreate', { subject, description }, null, { state: 'open' });
    const before = overviewOf(create).taskActivity!;
    expect(before.tasks).toMatchObject([{ subject, description }]);
    expect(before.tasks[0].id).toBeUndefined();
    const { rerender } = render(<ToolActivityDetails activity={before} />);

    const after = overviewOf(
      { ...create, state: 'done', output: said(1, subject) },
      call('TaskUpdate', { taskId: '1', status: 'completed' }, 'Updated task #1 status'),
    ).taskActivity!;
    expect(after.tasks).toMatchObject([{ id: '1', subject, description, status: 'completed' }]);
    rerender(<ToolActivityDetails activity={after} />);
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
    expect(screen.getByText('1 of 1 marked completed')).toBeInTheDocument();
  });

  it('are what the plan of a Codex agent says, which draws no row', () => {
    const plan = [
      { step: 'Inspect failures', status: 'completed' },
      { step: 'Repair tests', status: 'in_progress' },
    ];
    const rows = rowsOf(call('update_plan', { explanation: null, plan }, null));
    const { container } = render(<EventList events={rows} jobId="job" presentation="detailed" />);
    expect(container).toBeEmptyDOMElement();
    expect(buildActivityOverview(rows).taskActivity?.tasks).toMatchObject([
      { subject: 'Inspect failures' },
      { subject: 'Repair tests' },
    ]);
  });
});

describe('a call that starts a subagent', () => {
  it('returned, which does not say that a background agent did', () => {
    const input = {
      description: 'Review tests',
      subagent_type: 'Explore',
      run_in_background: true,
      prompt: 'Review test coverage without changing files.',
    };
    render(
      <EventList events={rowsOf(call('Task', input, 'Started in background.'))} jobId="job" />,
    );
    expect(screen.queryByText('Completed')).not.toBeInTheDocument();
    fireEvent.click(stepToggle('Review tests'));
    expect(screen.getByText('Background requested')).toBeInTheDocument();
    expect(screen.getByText('Review test coverage without changing files.')).toBeInTheDocument();
    expect(screen.queryByText('Completed')).not.toBeInTheDocument();
  });

  it('shows the state of the agent that an interrupted wait was for', () => {
    const receiverThreadIds = ['child'];
    const wait = call(
      'wait',
      { receiverThreadIds },
      { receiverThreadIds, agentsStates: { child: { status: 'running' } } },
      { state: 'stopped' },
    );
    render(<EventList events={rowsOf(wait)} jobId="job" />);
    fireEvent.click(screen.getByRole('button', { name: /Cancelled/ }));
    expect(screen.getByText('Running')).toBeInTheDocument();
    expect(screen.queryByText('Completed')).not.toBeInTheDocument();
  });

  it('is not an MCP tool of the same name', () => {
    // As Codex records one: the tool's own name, and the server it went to.
    const review = call(
      'review__task',
      { description: 'Review the change', prompt: 'Review.' },
      'Looks good.',
      { facts: { server: 'session' } },
    );
    const rows = rowsOf(review);
    render(<EventList events={rows} jobId="job" />);
    const toggle = stepToggle('review · task');
    expect(toggle).toHaveTextContent('Looks good.');
    expect(toggle.querySelector('[data-tool-kind]')).toHaveAttribute('data-tool-kind', 'mcp');
    expect(buildActivityOverview(rows).subagents).toEqual([]);
    cleanup();

    renderInspector(review);
    expect(screen.queryByRole('region', { name: 'Subagent reply' })).not.toBeInTheDocument();
    expect(screen.queryByText(/The agent.s reply was not recorded/)).not.toBeInTheDocument();
  });
});

describe('what a subagent answered', () => {
  function delegation(background: boolean, words: string, structured: object) {
    const input = {
      description: 'Inspect the workspace',
      prompt: 'Reply with the word inspected.',
      subagent_type: 'Explore',
      run_in_background: background,
    };
    return call('Agent', input, [{ type: 'text', text: words }], {
      data: { structured_output: structured },
    });
  }
  const ANSWERED = delegation(false, '## Findings\n\n- inspected', {
    status: 'completed',
    agentId: 'aa9397b543b5f2ff7',
    agentType: 'Explore',
  });

  it('is on its card what the call returned to the main agent', () => {
    const cards = renderCards(ANSWERED);
    const reply = within(cards).getByRole('region', { name: 'Subagent reply' });
    expect(within(reply).getByText('Completed')).toBeInTheDocument();
    expect(within(reply).getByRole('heading', { name: 'Findings' })).toBeInTheDocument();
    expect(within(reply).getByRole('listitem')).toHaveTextContent('inspected');
    expect(cards).not.toHaveTextContent('"type"');
    expect(within(cards).queryByText('Agent state not recorded')).not.toBeInTheDocument();
  });

  it('is the same in the inspector', () => {
    renderInspector(ANSWERED);
    const reply = screen.getByRole('region', { name: 'Subagent reply' });
    expect(within(reply).getByText('Completed')).toBeInTheDocument();
    expect(within(reply).getByRole('listitem')).toHaveTextContent('inspected');
    expect(reply).not.toHaveTextContent('"type"');
  });

  it('is not the notice that it was started in the background', () => {
    const notice =
      'Async agent launched successfully.\nagentId: a0bc416394db49101\nThe agent is working in the background.';
    const cards = renderCards(
      delegation(true, notice, {
        isAsync: true,
        status: 'async_launched',
        agentId: 'a0bc416394db49101',
      }),
    );
    expect(
      within(cards).getByText('Started in the background, so this call has no reply.'),
    ).toBeInTheDocument();
    expect(cards).not.toHaveTextContent('Async agent launched successfully');
    expect(within(cards).queryByText('Completed')).not.toBeInTheDocument();
  });

  it('is said to be missing for a launch that reports neither an answer nor a state', () => {
    const input = { task_name: 'Review', message: 'Review the change.' };
    const cards = renderCards(call('spawn_agent', input, { agent_id: 'reviewer' }));
    expect(within(cards).getByText('Agent state not recorded')).toBeInTheDocument();
    expect(within(cards).queryByRole('region', { name: 'Subagent reply' })).not.toBeInTheDocument();
  });

  const task = (answer: string) =>
    call(
      'task',
      { description: 'Review the change', prompt: 'Review.', subagent_type: 'general' },
      answer,
    );

  it('is read out of the envelope of OpenCode and Kilo', () => {
    const cards = renderCards(
      task(
        '<task id="ses_child" state="completed">\n<task_result>\n## Review\n\n- No issues.\n</task_result>\n</task>',
      ),
    );
    const reply = within(cards).getByRole('region', { name: 'Subagent reply' });
    expect(within(reply).getByRole('heading', { name: 'Review' })).toBeInTheDocument();
    expect(within(reply).getByRole('listitem')).toHaveTextContent('No issues.');
    expect(cards).not.toHaveTextContent('task_result');
    expect(within(cards).queryByRole('note')).not.toBeInTheDocument();
  });

  it('is said to be cut when only its start was stored', () => {
    const clipped = `<task id="ses_child" state="completed">\n<task_result>\n${'finding '.repeat(600)}`;
    const cards = renderCards(task(clipped.slice(0, 4000)));
    expect(within(cards).getByRole('note')).toHaveTextContent('The stored reply was cut short.');
  });

  it('is what the wait for a Codex agent returned', () => {
    const receiverThreadIds = ['worker'];
    const cards = renderCards(
      call(
        'spawn_agent',
        { prompt: 'Review the change.', receiverThreadIds },
        { receiverThreadIds, agentsStates: { worker: { status: 'running', message: null } } },
      ),
      call(
        'wait',
        { receiverThreadIds },
        {
          receiverThreadIds,
          agentsStates: { worker: { status: 'completed', message: '**No issues** found.' } },
        },
      ),
    );
    const reply = within(cards).getByRole('region', { name: 'Subagent reply' });
    expect(reply).toHaveTextContent('No issues found.');
    expect(within(reply).getByText('No issues').tagName).toBe('STRONG');
    expect(within(cards).getAllByText('Completed')).toHaveLength(1);
  });
});

it('lists what a subagent did under the call that started it, each a way to its step', () => {
  const spans = [
    call('Agent', { description: 'Review' }, 'No issues.'),
    call('Read', { file_path: 'src/a.py' }, 'x', { agent: 1 }),
    call('Bash', { command: 'make' }, 'Error 1', { agent: 1, state: 'failed' }),
  ];
  const [launch, ...delegated] = stepsOfTurn({
    jobId: 'ajob_1',
    turnNo: 1,
    attempts: [attemptLog(spans)],
  });
  expect(launch.delegatedKeys).toEqual(delegated.map(({ key }) => key));
  const onSelectStep = vi.fn();
  render(
    <ToolStepDetails
      step={launch}
      tab="summary"
      delegatedSteps={delegated}
      onSelectStep={onSelectStep}
      onSelectTab={vi.fn()}
    />,
  );
  expect(screen.getByRole('button', { name: /^Step 2.*Completed$/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /^Step 3.*Failed$/ }));
  expect(onSelectStep).toHaveBeenCalledExactlyOnceWith('1:3');
});
