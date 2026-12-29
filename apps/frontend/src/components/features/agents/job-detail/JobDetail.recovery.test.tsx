// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { forkAgentJob, listAllAgentThreadEvents, setAgentGoal } from '@/lib/api/agents';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { listSkills } from '@/lib/api/skills';
import { JobDetail } from './JobDetail';
import type { AgentJob } from '@/components/features/agents/types';
import { skillSummary } from '@/test/skills';
import { ForkConfirmDialog } from '@/components/features/agents/fork/DeferredForkDialog';
import '@/test/composerParts';

answerQueue('ajob_2', 'cancelled', { latest_turn_no: 2 });

vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

const HISTORY = [
  { id: 1, role: 'user' as const, content: 'Find the bug', jobId: 'ajob_1' },
  { id: 2, role: 'assistant' as const, content: 'Found it', jobId: 'ajob_1' },
];

/** A conversation's second run, stopped by its owner after it changed a file. */
function stoppedRun(overrides: Partial<AgentJob> = {}): AgentJob {
  return displayJob({
    id: 'ajob_2',
    threadId: 'athr_1',
    turnNo: 2,
    title: 'Fix the bug',
    prompt: 'Fix the bug and add a test',
    state: 'cancelled',
    stateNote: 'Stopped by you',
    sandboxId: 'asbx_1',
    workspaceShared: true,
    nativeForkAvailable: false,
    nativeForkUnavailable: 'not_succeeded',
    events: [{ kind: 'message', text: 'Editing the parser.', attemptNo: 1 }],
    diffFiles: ['src/parser.ts'],
    threadMessages: HISTORY,
    historyTurns: [
      {
        jobId: 'ajob_1',
        turnNo: 1,
        state: 'done',
        forkable: true,
        messages: HISTORY,
        events: [{ kind: 'message', text: 'Found it', attemptNo: 1 }],
      },
    ],
    ...overrides,
  });
}

const card = () => screen.getByText('Run stopped').parentElement!.parentElement!;
const box = () => screen.getByRole('textbox', { name: 'Add a follow-up' });

// The page has loaded it by the time that a reader can ask for it.
beforeAll(() => ForkConfirmDialog.load());

beforeEach(() => {
  vi.mocked(submitThreadMessage).mockReset().mockResolvedValue({ pending: null, job: null });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  sessionStorage.clear();
  localStorage.clear();
});

describe('the card of a stopped run', () => {
  it('says Changes is the whole workspace, and offers Resume, Retry and a fork', async () => {
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    fireEvent.click(within(card()).getByRole('button', { name: 'About Run stopped' }));
    expect(screen.getByRole('dialog', { name: 'About Run stopped' })).toHaveTextContent(
      'View changes shows every change in this task’s workspace, not only this run’s.',
    );
    const resume = within(card()).getByRole('button', { name: 'Resume' });
    await waitFor(() => expect(resume).not.toHaveAttribute('aria-disabled'));
    expect(within(card()).getByRole('button', { name: 'Retry' })).not.toHaveAttribute(
      'aria-disabled',
    );
    expect(within(card()).getByRole('button', { name: 'Fork from run 1' })).toBeInTheDocument();
  });

  it('Resume asks the agent to continue, as the run’s own idle-only action', async () => {
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    const resume = within(card()).getByRole('button', { name: 'Resume' });
    await waitFor(() => expect(resume).not.toHaveAttribute('aria-disabled'));
    fireEvent.change(box(), { target: { value: 'my unsent draft' } });
    fireEvent.click(resume);
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith(
        'athr_1',
        {
          prompt: 'Continue from where you stopped.',
          require_idle: true,
          expected_latest_job_id: 'ajob_2',
        },
        { requestId: 'resume:v1:athr_1:ajob_2' },
      ),
    );
    expect(box()).toHaveValue('my unsent draft');
  });

  it('leaves a goal in the box, and says nothing of it, while Resume is on its way', async () => {
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    const resume = within(card()).getByRole('button', { name: 'Resume' });
    await waitFor(() => expect(resume).not.toHaveAttribute('aria-disabled'));
    fireEvent.change(box(), { target: { value: '/goal Ship it' } });
    // In one tick, before the box is drawn as waiting.
    await act(async () => {
      fireEvent.click(resume);
      fireEvent.keyDown(box(), { key: 'Enter' });
    });
    expect(submitThreadMessage).toHaveBeenCalledOnce();
    expect(setAgentGoal).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(box()).toHaveValue('/goal Ship it');
  });

  it('Retry sends the run’s message again', async () => {
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    const retry = within(card()).getByRole('button', { name: 'Retry' });
    await waitFor(() => expect(retry).not.toHaveAttribute('aria-disabled'));
    fireEvent.click(retry);
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith(
        'athr_1',
        {
          prompt: 'Fix the bug and add a test',
          require_idle: true,
          expected_latest_job_id: 'ajob_2',
        },
        { requestId: 'retry:v1:athr_1:ajob_2' },
      ),
    );
    expect(submitThreadMessage).toHaveBeenCalledOnce();
  });

  it('sends the skills chosen in the box with Resume and Retry', async () => {
    vi.mocked(listSkills).mockResolvedValue([
      skillSummary({
        id: 7,
        name: 'Review',
        description: 'Review changes',
        revision: 2,
        default_enabled: true,
      }),
    ]);
    render(
      <JobDetail
        userId="alice"
        job={stoppedRun({
          skills: [{ id: 7, name: 'Review', description: 'Review changes', revision: 1 }],
        })}
      />,
    );
    const retry = within(card()).getByRole('button', { name: 'Retry' });
    await waitFor(() => expect(retry).not.toHaveAttribute('aria-disabled'));
    fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
    fireEvent.click(screen.getByRole('menuitem', { name: /Skills\s*1/ }));
    fireEvent.click(await screen.findByRole('switch'));
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    fireEvent.click(retry);
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith(
        'athr_1',
        expect.objectContaining({ prompt: 'Fix the bug and add a test', skill_ids: [] }),
        { requestId: 'retry:v1:athr_1:ajob_2' },
      ),
    );
  });

  it('keeps Retry on screen with the reason when the message had files', async () => {
    render(<JobDetail userId="alice" job={stoppedRun({ attachmentCount: 1 })} />);
    const retry = within(card()).getByRole('button', { name: 'Retry' });
    expect(retry).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(retry);
    fireEvent.focus(retry);
    expect(
      await screen.findByText(
        'Its files cannot be sent again. Send the message yourself and attach them.',
      ),
    ).toBeInTheDocument();
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('forks from the earlier run through the page’s Fork confirmation', async () => {
    vi.mocked(forkAgentJob).mockResolvedValue({ id: 'ajob_fork' } as never);
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    fireEvent.click(within(card()).getByRole('button', { name: 'Fork from run 1' }));
    const dialog = screen.getByRole('dialog', { name: 'Fork this task?' });
    expect(dialog).toHaveTextContent('its own copy of the files');
    expect(forkAgentJob).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Fork' }));
    await waitFor(() =>
      expect(forkAgentJob).toHaveBeenCalledWith('ajob_1', { workspace: 'own', rewind: false }),
    );
  });

  it('keeps the fork unavailable, with the page’s reason, while a run goes in the workspace', async () => {
    render(<JobDetail userId="alice" job={stoppedRun({ nativeForkUnavailable: 'running' })} />);
    const fork = within(card()).getByRole('button', { name: 'Fork from run 1' });
    expect(fork).toHaveAttribute('aria-disabled', 'true');
    expect(fork).toHaveAccessibleDescription('Wait for the run to finish.');
    fireEvent.click(fork);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(forkAgentJob).not.toHaveBeenCalled();
  });

  it('offers no fork when no earlier run can be forked from', () => {
    render(<JobDetail userId="alice" job={stoppedRun({ turnNo: 1, historyTurns: [] })} />);
    expect(within(card()).getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(within(card()).queryByRole('button', { name: /^Fork/ })).not.toBeInTheDocument();
  });
});

describe('the follow-up composer’s commands', () => {
  function run(command: string) {
    fireEvent.change(box(), { target: { value: command } });
    fireEvent.keyDown(box(), { key: 'Enter' });
  }

  it('/fork gives the task menu’s reason on a stopped run, and opens nothing', async () => {
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    run('/fork');
    expect(
      await screen.findByText(
        'This run did not finish successfully. Fork from an earlier reply instead.',
      ),
    ).toHaveAttribute('role', 'status');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(box()).toHaveValue('');
  });

  it('/fork asks in the page’s Fork confirmation on a run that can be forked', async () => {
    render(
      <JobDetail
        userId="alice"
        job={stoppedRun({
          state: 'done',
          nativeForkAvailable: true,
          nativeForkUnavailable: undefined,
        })}
      />,
    );
    run('/fork');
    expect(await screen.findByRole('dialog', { name: 'Fork this task?' })).toBeInTheDocument();
    expect(forkAgentJob).not.toHaveBeenCalled();
  });

  it('/retry sends the run’s message again, and /stop says nothing is running', async () => {
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    await waitFor(() =>
      expect(within(card()).getByRole('button', { name: 'Retry' })).not.toHaveAttribute(
        'aria-disabled',
      ),
    );
    run('/stop');
    expect(await screen.findByText('Nothing is running.')).toBeInTheDocument();
    run('/retry');
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith(
        'athr_1',
        expect.objectContaining({ prompt: 'Fix the bug and add a test', require_idle: true }),
        { requestId: 'retry:v1:athr_1:ajob_2' },
      ),
    );
  });

  it.each([
    [
      'with a space after it',
      (text: HTMLElement) => fireEvent.change(text, { target: { value: '/retry ' } }),
    ],
    [
      'after Escape closed the menu',
      (text: HTMLElement) => {
        fireEvent.change(text, { target: { value: '/retry' } });
        fireEvent.keyDown(text, { key: 'Escape' });
      },
    ],
  ])('/retry typed %s still sends the run’s message again', async (_, type) => {
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    await waitFor(() =>
      expect(within(card()).getByRole('button', { name: 'Retry' })).not.toHaveAttribute(
        'aria-disabled',
      ),
    );
    type(box());
    expect(screen.queryByRole('listbox', { name: 'Commands' })).not.toBeInTheDocument();
    fireEvent.keyDown(box(), { key: 'Enter' });
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith(
        'athr_1',
        expect.objectContaining({
          prompt: 'Fix the bug and add a test',
          require_idle: true,
          expected_latest_job_id: 'ajob_2',
        }),
        { requestId: 'retry:v1:athr_1:ajob_2' },
      ),
    );
    expect(submitThreadMessage).toHaveBeenCalledOnce();
    expect(box()).toHaveValue('');
  });

  it('sends a message that only starts with a command’s name', async () => {
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    await waitFor(() =>
      expect(within(card()).getByRole('button', { name: 'Retry' })).not.toHaveAttribute(
        'aria-disabled',
      ),
    );
    run('/retry with the parser tests first');
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledOnce());
    const [threadId, body, options] = vi.mocked(submitThreadMessage).mock.calls[0];
    expect(threadId).toBe('athr_1');
    expect(body.prompt).toBe('/retry with the parser tests first');
    expect(body).not.toHaveProperty('require_idle');
    expect(options).toBeUndefined();
  });

  it('takes a command’s reason away once it no longer applies', async () => {
    const { rerender } = render(<JobDetail userId="alice" job={stoppedRun()} />);
    run('/stop');
    expect(await screen.findByText('Nothing is running.')).toHaveAttribute('role', 'status');
    // A run starts before the owner types again: there is something to stop now.
    rerender(
      <JobDetail
        userId="alice"
        job={stoppedRun({ state: 'running', conversationState: 'running' })}
      />,
    );
    await waitFor(() => expect(screen.queryByText('Nothing is running.')).not.toBeInTheDocument());
  });

  it('/diff opens the workspace’s Git view, and /model the model picker', async () => {
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    run('/diff');
    const workspace = screen.getByRole('region', { name: 'Task workspace' });
    expect(within(workspace).getByRole('tab', { name: /^Git/ })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await screen.findByRole('button', { name: /Model for this run/ });
    run('/model');
    expect(await screen.findByRole('dialog', { name: 'Model for this run' })).toBeInTheDocument();
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('/export downloads the task log', async () => {
    vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
    const { saveFile } = await import('@/lib/saveFile');
    render(<JobDetail userId="alice" job={stoppedRun()} />);
    run('/export');
    await waitFor(() =>
      expect(saveFile).toHaveBeenCalledWith(expect.any(Blob), 'task-log-athr_1.ndjson'),
    );
    expect(listAllAgentThreadEvents).toHaveBeenCalledWith('ajob_2', expect.anything());
  });
});
