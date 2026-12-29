// @vitest-environment jsdom
import { answerQueue, navigation } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import { jobRow } from '@/test/agentJobs';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Toaster } from 'react-hot-toast';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  forkAgentJob,
  getAgentJob,
  listAllAgentThreadEvents,
  type AgentJobApi,
} from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { forkRefusedEn } from '@/lib/i18n/dictionaries/forkRefused';
import { forkRefusedZhCN } from '@/lib/i18n/dictionaries/forkRefused.zh-CN';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { composerDraftStorageKey } from '@/components/features/agents/composer/useComposerDraft';
import { JobDetail } from './JobDetail';
import type { AgentJob } from '@/components/features/agents/types';
import { ForkConfirmDialog } from '@/components/features/agents/fork/DeferredForkDialog';
// Loaded on first use: here before the first test, so that no wait includes it.
import '../fork/forkRefused';
import '../fork/lostFork';

answerQueue('ajob_1', 'succeeded');

function makeJob(overrides: Partial<AgentJob> = {}): AgentJob {
  return displayJob({
    prompt: 'Current task\nwith all of its detail.',
    sandboxId: 'asbx_1',
    workspaceShared: true,
    nativeForkAvailable: true,
    events: [{ kind: 'message', text: 'I found the **cause**.', attemptNo: 1 }],
    ...overrides,
  });
}

const HISTORY = [
  { id: 1, role: 'user' as const, content: 'Earlier question', jobId: 'ajob_0' },
  {
    id: 2,
    role: 'assistant' as const,
    content: 'Earlier answer',
    jobId: 'ajob_0',
  },
];

const dialog = () => screen.getByRole('dialog');
const SHARED = /Both tasks share one workspace/;
const OWN_COPY = 'It gets its own copy of the files. This task stays as it is.';
const OWN_THEN = /its own copy of the files, as they were at that point/;
const NOW = /they are copied as they are now/;
const OWN = { workspace: 'own', rewind: false };

// The page has loaded it by the time that a reader can ask for it.
beforeAll(() => ForkConfirmDialog.load());

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

describe('confirming a fork', () => {
  it('says why the service could not make it, in the reader’s language', async () => {
    const message = forkRefusedEn['fork.refused.diskFull'];
    vi.mocked(forkAgentJob).mockRejectedValue(new APIError('native_fork_failed', message, 409));
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    await loadDictionary('zh-CN');
    render(
      <LocaleProvider>
        <JobDetail job={makeJob()} />
      </LocaleProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: '从这里 Fork' }));
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));

    expect(await screen.findByText(forkRefusedZhCN['fork.refused.diskFull'])).toBeInTheDocument();
  });

  it('asks in the page’s own dialog, says which files it copies, and creates nothing until confirmed', async () => {
    const confirm = vi.spyOn(globalThis, 'confirm');
    vi.mocked(forkAgentJob).mockResolvedValue({ id: 'ajob_fork' } as never);
    render(<JobDetail job={makeJob()} />);

    fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Fork' }));
    expect(dialog()).toHaveAccessibleName('Fork this task?');
    expect(dialog()).toHaveTextContent(OWN_COPY);
    expect(dialog()).not.toHaveTextContent(SHARED);
    expect(dialog()).not.toHaveTextContent(NOW);
    expect(within(dialog()).getByRole('button', { name: 'Fork' })).toHaveFocus();
    expect(forkAgentJob).not.toHaveBeenCalled();

    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('ajob_1', OWN));
    expect(navigation.push).toHaveBeenCalledWith('/ajob_fork');
    expect(confirm).not.toHaveBeenCalled();
  });

  it.each([
    ['Cancel', () => fireEvent.click(within(dialog()).getByRole('button', { name: 'Cancel' }))],
    ['Escape', () => fireEvent.keyDown(dialog(), { key: 'Escape' })],
  ])('creates nothing when the owner chooses %s', (_way, dismiss) => {
    render(<JobDetail job={makeJob()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Fork from here' }));
    dismiss();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(forkAgentJob).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Fork from here' })).not.toHaveAttribute(
      'aria-disabled',
    );
  });

  it('forks the settled current native session', async () => {
    const held = deferred<unknown>();
    vi.mocked(forkAgentJob).mockReturnValue(held.promise as never);
    const { rerender } = render(
      <JobDetail
        job={makeJob({
          events: [
            { kind: 'message', text: 'Intermediate update', attemptNo: 1 },
            { kind: 'message', text: 'Final answer', attemptNo: 1 },
          ],
        })}
      />,
    );

    expect(screen.getAllByRole('button', { name: 'Fork from here' })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Fork from here' }));
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));
    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('ajob_1', OWN));

    const working = screen.getByRole('button', { name: 'Creating fork…' });
    expect(working).toHaveAttribute('aria-busy', 'true');
    fireEvent.click(working);
    fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
    expect(screen.getByRole('menuitem', { name: 'Creating fork…' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });

    await act(async () => held.resolve({ id: 'ajob_fork', thread_id: 'thread-fork' }));
    expect(navigation.push).toHaveBeenCalledWith('/ajob_fork');
    fireEvent.click(screen.getByRole('button', { name: 'Creating fork…' }));
    expect(forkAgentJob).toHaveBeenCalledTimes(1);

    rerender(
      <JobDetail
        job={makeJob({
          id: 'ajob_fork',
          events: [{ kind: 'message', text: 'Forked answer', attemptNo: 1 }],
        })}
      />,
    );
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Fork from here' })).not.toHaveAttribute(
        'aria-disabled',
      ),
    );
  });

  it('tells the task list about the new task, and reads it again after a failure', async () => {
    const changes: string[][] = [];
    const stop = onAgentSessionsChanged((change) => changes.push(change.threadIds));
    vi.mocked(forkAgentJob)
      .mockResolvedValueOnce({ id: 'ajob_fork', thread_id: 'thread-fork' } as never)
      .mockRejectedValueOnce(new APIError('UNKNOWN_ERROR', 'Gateway timeout', 504));
    try {
      const { rerender } = render(<JobDetail job={makeJob()} />);
      fireEvent.click(screen.getByRole('button', { name: 'Fork from here' }));
      fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));
      await waitFor(() => expect(changes).toEqual([['thread-fork']]));

      rerender(<JobDetail job={makeJob({ id: 'ajob_2' })} />);
      fireEvent.click(screen.getByRole('button', { name: 'Fork from here' }));
      fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));
      // A lost response can hide a fork the server made.
      await waitFor(() => expect(changes).toEqual([['thread-fork'], []]));
      expect(await screen.findByText('Gateway timeout')).toBeInTheDocument();
    } finally {
      stop();
    }
  });

  it('offers exactly one Fork action at the final assistant boundary of a turn', async () => {
    vi.mocked(forkAgentJob).mockResolvedValue({ id: 'ajob_boundary_fork' } as never);
    render(
      <JobDetail
        job={makeJob({
          turnNo: 2,
          historyTurns: [
            {
              jobId: 'ajob_0',
              turnNo: 1,
              state: 'done',
              forkable: true,
              messages: HISTORY,
              events: [
                { kind: 'message', text: 'Intermediate assistant update', attemptNo: 1 },
                {
                  kind: 'tool_use',
                  tool: 'Read',
                  detail: 'README.md',
                  output: [],
                  attemptNo: 1,
                },
                { kind: 'message', text: 'Final settled answer', attemptNo: 1 },
              ],
            },
          ],
        })}
      />,
    );

    const historicalTurn = within(screen.getByLabelText('Run 1'));
    expect(historicalTurn.getAllByRole('button', { name: 'Fork from here' })).toHaveLength(1);
    expect(historicalTurn.queryByRole('button', { name: 'Edit & rewind' })).not.toBeInTheDocument();
    fireEvent.click(historicalTurn.getByRole('button', { name: 'Fork from here' }));
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));

    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('ajob_0', OWN));
  });
});

describe('the files a copy gets', () => {
  const rows = (later: Partial<AgentJobApi>) => [
    jobRow({ id: 'ajob_0', thread_id: 'thread-1', turn_no: 1, state: 'succeeded' }),
    jobRow({ id: 'ajob_1', thread_id: 'thread-1', turn_no: 2, state: 'succeeded', ...later }),
  ];
  const twoTurns = makeJob({
    turnNo: 2,
    threadMessages: HISTORY,
    historyTurns: [
      {
        jobId: 'ajob_0',
        turnNo: 1,
        state: 'done',
        forkable: true,
        messages: HISTORY,
        events: [{ kind: 'message', text: 'Earlier answer', attemptNo: 1 }],
      },
    ],
  });

  it('are those of now where the point was not saved, and the dialog says so', () => {
    render(<JobDetail job={twoTurns} threadJobs={rows({ files_saved: false })} />);
    fireEvent.click(screen.getByRole('button', { name: 'Edit & rewind' }));
    expect(dialog()).toHaveTextContent(NOW);
    expect(dialog()).not.toHaveTextContent(OWN_THEN);
  });

  it('are said to be those of now when the point is gone by then', async () => {
    vi.stubGlobal('matchMedia', () => ({
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    vi.mocked(forkAgentJob).mockResolvedValue({ id: 'ajob_fork', fork_files: 'now' } as never);
    render(
      <>
        <JobDetail job={twoTurns} threadJobs={rows({ files_saved: true })} />
        <Toaster />
      </>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Edit & rewind' }));
    expect(dialog()).toHaveTextContent(OWN_THEN);
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork and edit' }));
    await waitFor(() =>
      expect(document.body).toHaveTextContent('The files of that point are no longer saved'),
    );
  });
});

describe('a new chat in the same workspace', () => {
  it('goes on from the shown turn, on the same files, once the owner confirms it', async () => {
    vi.mocked(forkAgentJob).mockResolvedValue({ id: 'ajob_chat' } as never);
    render(<JobDetail job={makeJob()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'New chat in this workspace' }));
    expect(dialog()).toHaveAccessibleName('Start a new chat in this workspace?');
    expect(dialog()).toHaveTextContent(SHARED);
    expect(dialog()).not.toHaveTextContent(/copy/);
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Start chat' }));
    await waitFor(() =>
      expect(forkAgentJob).toHaveBeenCalledWith('ajob_1', { workspace: 'shared', rewind: false }),
    );
    expect(navigation.push).toHaveBeenCalledWith('/ajob_chat');
  });

  it('is unavailable where a Fork is, for the same reason', () => {
    render(<JobDetail job={makeJob({ archivedAt: '2026-09-10T00:00:00Z' })} />);
    fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
    expect(
      screen.getByRole('menuitem', { name: 'New chat in this workspace' }),
    ).toHaveAccessibleDescription('Unarchive this task to fork it.');
  });
});

describe('Edit & rewind', () => {
  it.each([
    ['failed', 'Run 2', 'Retry this failed prompt'],
    ['current', 'Run 3', 'Current task\nwith all of its detail.'],
  ])('rewinds the %s turn from the nearest successful boundary', async (_turn, label, prompt) => {
    vi.mocked(forkAgentJob).mockResolvedValue({
      id: 'ajob_rewind_failed',
      thread_id: 'thread-rewind',
    } as never);
    render(
      <JobDetail
        userId="alice"
        job={makeJob({
          turnNo: 3,
          historyTurns: [
            {
              jobId: 'ajob_success',
              turnNo: 1,
              state: 'done',
              forkable: true,
              messages: HISTORY,
              events: [{ kind: 'message', text: 'Settled answer', attemptNo: 1 }],
            },
            {
              jobId: 'ajob_failed',
              turnNo: 2,
              state: 'failed',
              forkable: false,
              messages: [
                {
                  id: 3,
                  role: 'user',
                  content: 'Retry this failed prompt',
                  jobId: 'ajob_failed',
                },
                {
                  id: 4,
                  role: 'assistant',
                  content: 'Partial failed output',
                  jobId: 'ajob_failed',
                },
              ],
              events: [{ kind: 'message', text: 'Partial failed output', attemptNo: 1 }],
            },
          ],
        })}
      />,
    );

    const failedTurn = within(screen.getByLabelText('Run 2'));
    expect(failedTurn.queryByRole('button', { name: 'Fork from here' })).not.toBeInTheDocument();
    fireEvent.click(
      within(screen.getByLabelText(label)).getByRole('button', { name: 'Edit & rewind' }),
    );
    expect(dialog()).toHaveAccessibleName('Edit and rewind?');
    expect(dialog()).toHaveTextContent(OWN_COPY);
    expect(forkAgentJob).not.toHaveBeenCalled();
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork and edit' }));

    await waitFor(() =>
      expect(forkAgentJob).toHaveBeenCalledWith('ajob_success', { ...OWN, rewind: true }),
    );
    expect(
      JSON.parse(localStorage.getItem(composerDraftStorageKey('alice', 'thread-rewind'))!).value,
    ).toBe(prompt);
  });

  it('forks before a user prompt and keeps the edited message as the new task’s draft', async () => {
    vi.mocked(forkAgentJob).mockResolvedValue({
      id: 'ajob_rewind',
      thread_id: 'thread-rewind',
    } as never);
    const historicalTurn = {
      jobId: 'ajob_0',
      turnNo: 1,
      state: 'done' as const,
      forkable: true,
      messages: HISTORY,
      events: [{ kind: 'message' as const, text: 'Earlier answer', attemptNo: 1 }],
    };
    render(
      <JobDetail
        job={makeJob({ turnNo: 2, threadMessages: HISTORY, historyTurns: [historicalTurn] })}
        userId="alice"
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Edit & rewind' }));
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork and edit' }));
    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/ajob_rewind'));
    expect(forkAgentJob).toHaveBeenCalledWith('ajob_0', { ...OWN, rewind: true });

    cleanup();
    render(
      <JobDetail
        job={makeJob({ id: 'ajob_rewind', threadId: 'thread-rewind', turnNo: 1 })}
        userId="alice"
      />,
    );
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Add a follow-up' })).toHaveValue(
        'Current task\nwith all of its detail.',
      ),
    );
  });
});

describe('a Fork control that cannot fork', () => {
  it.each([
    [{ state: 'running' as const }, 'Wait for the run to finish.'],
    [
      { nativeForkAvailable: false, nativeForkUnavailable: 'subscription' as const },
      'A run on your own subscription cannot be forked yet.',
    ],
    [{ archivedAt: '2026-09-10T00:00:00Z' }, 'Unarchive this task to fork it.'],
  ])('stays in the menu, unavailable, and says why: %o', (overrides, reason) => {
    render(<JobDetail job={makeJob(overrides)} />);
    fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
    const fork = screen.getByRole('menuitem', { name: 'Fork' });
    expect(fork).toHaveAttribute('aria-disabled', 'true');
    expect(fork).toHaveAccessibleDescription(reason);
    fireEvent.click(fork);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(forkAgentJob).not.toHaveBeenCalled();
  });

  /** A settled earlier turn, as the server reports it while `reason` holds. */
  const storedTurn = (reason?: 'running' | 'runtime') => ({
    jobId: 'ajob_0',
    turnNo: 1,
    state: 'done' as const,
    forkable: reason === undefined,
    ...(reason ? { forkUnavailable: reason } : {}),
    messages: HISTORY,
    events: [{ kind: 'message' as const, text: 'Earlier answer', attemptNo: 1 }],
  });

  it.each([
    ['before the run started', undefined],
    ['after the run started', 'running' as const],
  ])(
    'keeps Fork from here and Edit & rewind on the messages while a run goes, and says why: read %s',
    (_read, reason) => {
      render(
        <JobDetail
          job={makeJob({
            turnNo: 2,
            state: 'running',
            nativeForkAvailable: false,
            nativeForkUnavailable: 'running',
            historyTurns: [storedTurn(reason)],
          })}
        />,
      );
      const forkHere = within(screen.getByLabelText('Run 1')).getByRole('button', {
        name: 'Fork from here',
      });
      const rewind = within(screen.getByLabelText('Run 2')).getByRole('button', {
        name: 'Edit & rewind',
      });
      for (const control of [forkHere, rewind]) {
        expect(control).toHaveAttribute('aria-disabled', 'true');
        expect(control).toHaveAccessibleDescription('Wait for the run to finish.');
        fireEvent.click(control);
      }
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(forkAgentJob).not.toHaveBeenCalled();
    },
  );

  it('keeps Fork from here on an archived task, unavailable until it is unarchived', () => {
    const archived = makeJob({ archivedAt: '2026-09-10T00:00:00Z' });
    const { rerender } = render(<JobDetail job={archived} />);
    const forkHere = screen.getByRole('button', { name: 'Fork from here' });
    expect(forkHere).toHaveAttribute('aria-disabled', 'true');
    expect(forkHere).toHaveAccessibleDescription('Unarchive this task to fork it.');
    fireEvent.click(forkHere);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    rerender(<JobDetail job={{ ...archived, archivedAt: null }} />);
    expect(screen.getByRole('button', { name: 'Fork from here' })).not.toHaveAttribute(
      'aria-disabled',
    );
  });

  it('says a fork is being created elsewhere on the reply’s Fork from here', () => {
    render(
      <JobDetail job={makeJob({ nativeForkAvailable: false, nativeForkUnavailable: 'forking' })} />,
    );
    const forkHere = screen.getByRole('button', { name: 'Fork from here' });
    expect(forkHere).toHaveAttribute('aria-disabled', 'true');
    expect(forkHere).toHaveAccessibleDescription(
      'A fork of this task is being created. Wait for it to finish.',
    );
  });

  it('offers no Fork from here or Edit & rewind at a turn the server cannot fork for a lasting reason', () => {
    render(<JobDetail job={makeJob({ turnNo: 2, historyTurns: [storedTurn('runtime')] })} />);
    const earlier = within(screen.getByLabelText('Run 1'));
    expect(earlier.queryByRole('button', { name: 'Fork from here' })).not.toBeInTheDocument();
    const current = within(screen.getByLabelText('Run 2'));
    expect(current.getByRole('button', { name: 'Fork from here' })).not.toHaveAttribute(
      'aria-disabled',
    );
    expect(current.queryByRole('button', { name: 'Edit & rewind' })).not.toBeInTheDocument();
  });
});

describe('a fork', () => {
  const copied = jobRow({
    id: 'ajob_copy',
    thread_id: 'thread-fork',
    turn_no: 1,
    state: 'succeeded',
    task_prompt: 'Find the cause',
    forked_from_job_id: 'ajob_parent',
  });
  const fork = () =>
    makeJob({ id: 'ajob_copy', threadId: 'thread-fork', forkSourceJobId: 'ajob_parent' });

  it('says in its header that it shares the workspace of the task it came from', async () => {
    vi.mocked(getAgentJob).mockResolvedValue(
      jobRow({ id: 'ajob_parent', title: 'Fix the parser', turn_no: 1, sandbox_id: 'asbx_1' }),
    );
    render(<JobDetail job={fork()} threadJobs={[copied]} />);
    const badge = await screen.findByRole('note', { name: 'Shared workspace' });
    await waitFor(() =>
      expect(badge).toHaveAccessibleDescription(
        'This task is a fork of “Fix the parser”. Both use the same files and Git repository, so a change in one shows in the other.',
      ),
    );
    expect(getAgentJob).toHaveBeenCalledWith('ajob_parent');
    // Its steps are read only once the trajectory asks for them.
    expect(listAllAgentThreadEvents).not.toHaveBeenCalled();
  });

  it('says nothing of sharing when it has a copy of the files', async () => {
    vi.mocked(getAgentJob).mockResolvedValue(
      jobRow({ id: 'ajob_parent', title: 'Fix the parser', sandbox_id: 'asbx_other' }),
    );
    render(<JobDetail job={fork()} threadJobs={[copied]} />);
    await waitFor(() => expect(getAgentJob).toHaveBeenCalledWith('ajob_parent'));
    await act(async () => undefined);
    expect(screen.queryByRole('note', { name: 'Shared workspace' })).not.toBeInTheDocument();
  });

  it('is not a fork without a parent', () => {
    render(<JobDetail job={makeJob()} />);
    expect(screen.queryByRole('note', { name: 'Shared workspace' })).not.toBeInTheDocument();
  });
});

describe('the copy’s header', () => {
  it('says which task it was forked from and links back to it', () => {
    render(
      <JobDetail
        job={makeJob({ forkedFrom: { jobId: 'ajob_source', title: 'Original task' } })}
        userId="owner"
      />,
    );

    const header = screen.getByRole('banner');
    expect(header).toHaveTextContent('Forked from Original task');
    expect(within(header).getByRole('link', { name: 'Original task' })).toHaveAttribute(
      'href',
      '/ajob_source',
    );
  });

  it('says nothing for a task that is no copy', () => {
    render(<JobDetail job={makeJob()} userId="owner" />);

    expect(screen.getByRole('banner')).not.toHaveTextContent('Forked from');
  });
});
