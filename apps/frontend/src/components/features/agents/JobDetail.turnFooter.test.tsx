// @vitest-environment jsdom
import { settledTurn } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getAgentJobGit,
  type AgentJobApi,
  type AgentThreadApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { toDisplayJob } from './adapt/jobAdapter';
import { JobDetail } from './JobDetail';

const LIVE_PATCH = [
  'diff --git a/src/app.ts b/src/app.ts',
  'index 111..222 100644',
  '--- a/src/app.ts',
  '+++ b/src/app.ts',
  '@@ -1 +1 @@',
  '-before',
  '+after',
  '',
].join('\n');

function rawJob(id: string, turn: number, overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return settledTurn(id, turn, {
    thread_id: 'footer-thread',
    title: 'Turn footers',
    runtime: 'codex',
    ...overrides,
  });
}

function toolCall(job: AgentJobApi, seq: number): AgentThreadEventApi {
  return {
    id: job.turn_no! * 100 + seq,
    job_id: job.id,
    turn_no: job.turn_no!,
    attempt_id: job.current_attempt_id!,
    seq,
    event_type: 'tool_use',
    payload: { id: `call-${seq}`, name: 'Bash', input: { command: `npm test -- ${seq}` } },
    created_at: null,
  };
}

/**
 * A conversation of two turns whose workspace has a change, as the page
 * receives it: opened at its newest turn, or at the earlier one's own URL.
 */
function conversation(
  newest: Partial<AgentJobApi> = {},
  {
    calls = 0,
    earlier = {},
    openAt = 'newest',
  }: { calls?: number; earlier?: Partial<AgentJobApi>; openAt?: 'earlier' | 'newest' } = {},
) {
  const jobs = [rawJob('earlier-turn', 1, earlier), rawJob('newest-turn', 2, newest)];
  const current = openAt === 'earlier' ? jobs[0] : jobs[1];
  const events = Array.from({ length: calls }, (_, index) => toolCall(current, index + 1));
  const thread: AgentThreadApi = {
    thread_id: 'footer-thread',
    jobs,
    messages: jobs.flatMap((job) => {
      const question = {
        id: job.turn_no! * 10,
        role: 'user' as const,
        content: job.task_prompt,
        job_id: job.id,
        created_at: null,
      };
      // A turn still running has not answered yet.
      if (job.state !== 'succeeded') return [question];
      const answer = { ...question, id: question.id + 1, role: 'assistant' as const };
      return [question, { ...answer, content: `Answer for ${job.id}` }];
    }),
  };
  return {
    job: toDisplayJob(current, {
      gitMetadata: {
        available: true,
        branch: 'main',
        changes: [{ code: ' M', path: 'src/app.ts' }],
      },
      events,
      thread,
      threadEvents: events,
    }),
    events,
    threadJobs: jobs,
    userId: 'footer-owner',
  };
}

function footerOf(jobId: string): HTMLElement {
  const footer = document.querySelector<HTMLElement>(`[data-block-key="${jobId}:footer"]`);
  if (!footer) throw new Error(`No footer for ${jobId}`);
  return footer;
}

/** What a turn needs for its reply to offer a fork. */
const FORKABLE = {
  sandbox_id: 'asbx_1',
  workspace_shared: true,
  native_fork_available: true,
} satisfies Partial<AgentJobApi>;

/** The names of a turn's last row's buttons, in order. */
function names(jobId: string): (string | null)[] {
  return within(footerOf(jobId))
    .getAllByRole('button')
    .map((button) => button.getAttribute('aria-label') ?? button.textContent);
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.mocked(getAgentJobGit)
    .mockReset()
    .mockResolvedValue({
      available: true,
      branch: 'agent/footer-thread',
      changes: [{ code: 'M', path: 'src/app.ts' }],
      patch: LIVE_PATCH,
      commits: [],
    });
});

afterEach(cleanup);

describe('the footer every turn ends with', () => {
  it('ends every turn with View execution, and only the last one with the workspace’s actions', () => {
    const workspace = { repo: TEMPORARY_WORKSPACE, sandbox_id: 'asbx_1' };
    render(<JobDetail {...conversation(workspace, { earlier: workspace })} />);
    expect(screen.getByRole('region', { name: 'Run 1' })).toContainElement(
      footerOf('earlier-turn'),
    );
    expect(names('earlier-turn')).toEqual(['Copy message', 'View execution']);
    expect(names('newest-turn')).toEqual([
      'View changes',
      'Download workspace',
      'Copy message',
      'View execution',
    ]);
  });

  it('draws every action in the same quiet style, with no filled or outlined one', () => {
    const { rerender } = render(
      <JobDetail {...conversation({ repo: TEMPORARY_WORKSPACE, sandbox_id: 'asbx_1' })} />,
    );
    const quiet = () => {
      const actions = [...footerOf('newest-turn').querySelectorAll('button, a')];
      for (const action of actions) {
        expect(action).toHaveClass('ui-button-ghost', 'ui-button-quiet');
        expect(action).not.toHaveClass('ui-button-primary');
        expect(action).not.toHaveClass('ui-button-secondary');
      }
      return actions.length;
    };
    expect(quiet()).toBe(4);
    rerender(
      <JobDetail
        {...conversation({
          published_pr_url: 'https://github.com/example/repository/pull/7',
          ...FORKABLE,
        })}
      />,
    );
    // View changes, Open PR, Review, Watch PR and merge, Copy, Fork from here, View execution.
    expect(quiet()).toBe(7);
  });

  it('has each reply’s Copy and Fork from here once, in its own turn’s row', () => {
    render(<JobDetail {...conversation(FORKABLE, { earlier: FORKABLE })} />);
    for (const [turn, jobId] of [
      ['Run 1', 'earlier-turn'],
      ['Run 2', 'newest-turn'],
    ] as const) {
      const region = within(screen.getByRole('region', { name: turn }));
      // The message has a Copy of its own, in its bubble.
      expect(region.getAllByRole('button', { name: 'Copy message' })).toHaveLength(2);
      expect(region.getAllByRole('button', { name: 'Fork from here' })).toHaveLength(1);
      expect(names(jobId)).toEqual(
        expect.arrayContaining(['Copy message', 'Fork from here', 'View execution']),
      );
    }
  });

  it('copies the reply from the row', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    render(<JobDetail {...conversation()} />);
    fireEvent.click(within(footerOf('newest-turn')).getByRole('button', { name: 'Copy message' }));
    expect(writeText).toHaveBeenCalledWith('Answer for newest-turn');
    expect(await screen.findByText('Message copied')).toHaveAttribute('role', 'status');
    vi.unstubAllGlobals();
  });

  it('gives no turn the workspace’s actions while the next one runs', () => {
    const workspace = { repo: TEMPORARY_WORKSPACE, sandbox_id: 'asbx_1' };
    render(
      <JobDetail
        {...conversation(
          { ...workspace, state: 'running', conversation_state: 'running' },
          { calls: 1, earlier: workspace },
        )}
      />,
    );
    const transcript = screen.getByRole('region', { name: 'Task progress' });
    expect(within(transcript).queryByRole('button', { name: 'View changes' })).toBeNull();
    expect(within(transcript).queryByRole('button', { name: 'Download workspace' })).toBeNull();
    // The header still opens the workspace.
    expect(screen.getByRole('button', { name: /^Changes/ })).toBeEnabled();
  });

  it('leaves saying a running turn is in progress to the transcript’s status line, above its call count', async () => {
    render(
      <JobDetail
        {...conversation({ state: 'running', conversation_state: 'running' }, { calls: 3 })}
      />,
    );
    const footer = footerOf('newest-turn');
    await waitFor(() =>
      expect(
        within(footer).getByRole('button', { name: 'Tool call measurements' }),
      ).toBeInTheDocument(),
    );
    // The transcript's line says what the agent is doing; the footer does not repeat it.
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent(
      'Running npm test -- 3',
    );
    expect(within(footer).queryByText('In progress')).not.toBeInTheDocument();
    // The count comes after View execution, in its row, so the first call moves no button.
    const count = within(footer).getByRole('button', { name: 'Tool call measurements' });
    expect(within(footer).getAllByRole('button')).toEqual([
      within(footer).getByRole('button', { name: 'View execution' }),
      count,
    ]);
    expect(count.closest('section')).not.toHaveClass('border');
    expect(count).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(count);
    expect(within(footer).getByRole('region', { name: 'Tool call measurements' })).toBeVisible();
  });

  it('leaves a running turn’s state before its first output to the status line and the pill, and a queued one’s too', async () => {
    const { rerender } = render(
      <JobDetail {...conversation({ state: 'running', conversation_state: 'running' })} />,
    );
    expect(await screen.findByRole('status', { name: 'Agent status' })).toHaveTextContent(
      'Setting up sandbox…',
    );
    expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent('Setting up');
    expect(within(footerOf('newest-turn')).queryByText('In progress')).not.toBeInTheDocument();

    rerender(
      <JobDetail
        {...conversation({
          state: 'queued',
          conversation_state: 'queued',
          current_attempt_id: null,
        })}
      />,
    );
    expect(screen.getByText('Waiting to start')).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent('Queued');
    expect(screen.queryByRole('status', { name: 'Agent status' })).not.toBeInTheDocument();
  });

  it('keeps the opened measurements open, and the focus on Hide, when the turn settles', async () => {
    const { rerender } = render(
      <JobDetail
        {...conversation({ state: 'running', conversation_state: 'running' }, { calls: 3 })}
      />,
    );
    const count = await within(footerOf('newest-turn')).findByRole('button', {
      name: 'Tool call measurements',
    });
    count.focus();
    fireEvent.click(count);
    expect(screen.getByRole('button', { name: 'Hide' })).toHaveFocus();

    rerender(<JobDetail {...conversation({}, { calls: 3 })} />);
    expect(footerOf('newest-turn')).not.toHaveTextContent('In progress');
    expect(screen.getByRole('region', { name: 'Tool call measurements' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Hide' })).toHaveFocus();
  });

  it('keeps Copy and Fork from here on the page, focus and tick too, when the turn is stored', async () => {
    vi.stubGlobal('navigator', {
      ...navigator,
      clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
    const events = [{ kind: 'message' as const, text: 'The first answer.', attemptNo: 1 }];
    const newest = displayJob({
      id: 'first',
      prompt: 'First question',
      sandboxId: 'asbx_1',
      workspaceShared: true,
      nativeForkAvailable: true,
      events,
    });
    const { rerender } = render(<JobDetail job={newest} />);
    const action = (name: string) => within(footerOf('first')).getByRole('button', { name });
    const [copy, fork] = [action('Copy message'), action('Fork from here')];
    copy.focus();
    fireEvent.click(copy);
    await waitFor(() => expect(copy.querySelector('[data-copied]')).not.toBeNull());
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');

    rerender(
      <JobDetail
        job={displayJob({
          ...newest,
          id: 'second',
          turnNo: 2,
          prompt: 'Second question',
          state: 'running',
          events: [],
          nativeForkAvailable: false,
          nativeForkUnavailable: 'running',
          historyTurns: [
            {
              jobId: 'first',
              turnNo: 1,
              state: 'done',
              forkable: false,
              forkUnavailable: 'running',
              messages: [{ id: 1, role: 'user', content: 'First question', jobId: 'first' }],
              events,
            },
          ],
        })}
      />,
    );
    expect(screen.getByRole('region', { name: 'Run 1' })).toContainElement(footerOf('first'));
    expect(names('first')).toEqual(['Copy message', 'Fork from here', 'View execution']);
    expect(action('Copy message')).toBe(copy);
    expect(action('Fork from here')).toBe(fork);
    expect(copy.querySelector('[data-copied]')).not.toBeNull();
    expect(copy).toHaveFocus();
    for (const call of focus.mock.calls) expect(call).toEqual([{ preventScroll: true }]);
    focus.mockRestore();
    vi.unstubAllGlobals();
  });

  it('leaves the workspace’s actions to the newest turn while the page still shows an earlier one', () => {
    render(<JobDetail {...conversation({}, { openAt: 'earlier' })} />);
    expect(document.querySelector('[data-block-key="newest-turn:footer"]')).toBeNull();
    expect(names('earlier-turn')).toEqual(['Copy message', 'View execution']);
  });

  it('offers View changes once on a stopped turn, in the card that says why above its footer', () => {
    render(
      <JobDetail
        {...conversation({
          state: 'cancelled',
          conversation_state: 'idle',
          repo: TEMPORARY_WORKSPACE,
          sandbox_id: 'asbx_1',
        })}
      />,
    );
    const turn = screen.getByRole('region', { name: 'Run 2' });
    const card = within(turn).getByText('Run stopped').parentElement!;
    const footer = footerOf('newest-turn');
    expect(within(card).getByRole('button', { name: 'View changes' })).toBeInTheDocument();
    expect(within(turn).getAllByRole('button', { name: 'View changes' })).toHaveLength(1);
    expect(within(footer).getByRole('button', { name: 'Download workspace' })).toBeInTheDocument();
    expect(within(footer).getAllByRole('button').at(-1)).toHaveAccessibleName('View execution');
    expect(card.compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
