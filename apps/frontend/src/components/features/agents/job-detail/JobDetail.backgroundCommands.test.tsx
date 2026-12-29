// @vitest-environment jsdom
import { settledTurn } from '@/test/jobDetailPage';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getAgentJobGit,
  type AgentJobApi,
  type AgentThreadApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { toDisplayJob } from '@/components/features/agents/adapt/jobAdapter';
import { JobDetail } from './JobDetail';
import { threadFields } from '@/test/agentJobs';
import { gitView } from '@/test/workspace';

vi.mocked(getAgentJobGit).mockResolvedValue(gitView({ branch: 'agent/loop-thread' }));

const LOOP = 'for i in $(seq 1 10); do echo "tick $i"; sleep 60; done';
const SERVER = 'npm run dev';
const OUTPUT = '/tmp/claude-11001/-workspace/5d0e/tasks';

function rawJob(id: string, turn: number): AgentJobApi {
  return settledTurn(id, turn, {
    thread_id: 'loop-thread',
    task_prompt: turn === 1 ? 'Start the dev server' : 'Using a bash loop, print a tick a minute',
    title: 'Background loop',
  });
}

/** `Bash` run in the background, as the host stores Claude Code 2.1.337's call and result. */
function startedInBackground(job: AgentJobApi, taskId: string, command: string) {
  const event = (seq: number, event_type: string, payload: Record<string, unknown>) =>
    ({
      id: job.turn_no! * 100 + seq,
      job_id: job.id,
      turn_no: job.turn_no!,
      attempt_id: job.current_attempt_id!,
      seq,
      event_type,
      payload,
      created_at: null,
    }) satisfies AgentThreadEventApi;
  const path = `${OUTPUT}/${taskId}.output`;
  return [
    event(1, 'tool_use', {
      name: 'Bash',
      id: `toolu_${taskId}`,
      input: { command, run_in_background: true },
    }),
    event(2, 'tool_result', {
      tool_use_id: `toolu_${taskId}`,
      is_error: false,
      content: `Command running in background with ID: ${taskId}. Output is being written to: ${path}`,
      structured_output: { backgroundTaskId: taskId, backgroundOutputPath: path },
    }),
    event(3, 'message', { text: "It's running in the background. I'll say done when it ends." }),
    event(4, 'lifecycle', { phase: 'result', text: '' }),
  ];
}

function fixture() {
  const jobs = [rawJob('history-turn', 1), rawJob('current-turn', 2)];
  const events = [
    ...startedInBackground(jobs[0], 'b_server', SERVER),
    ...startedInBackground(jobs[1], 'b_loop', LOOP),
  ];
  const thread: AgentThreadApi = {
    ...threadFields('loop-thread'),
    jobs,
    messages: jobs.map((job) => ({
      id: job.turn_no! * 10,
      role: 'user' as const,
      content: job.task_prompt,
      job_id: job.id,
      created_at: null,
    })),
  };
  return {
    job: toDisplayJob(jobs[1], {
      events: events.filter((event) => event.job_id === 'current-turn'),
      thread,
      threadEvents: events,
    }),
    events,
    threadJobs: jobs,
    userId: 'loop-owner',
  };
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(cleanup);

describe('a turn that ended with a command in the background', () => {
  it('says so under the turn and opens the Terminal from there', () => {
    render(<JobDetail {...fixture()} />);
    const left = screen.getByRole('region', { name: 'Commands started in the background' });
    expect(left).toHaveTextContent('1 command started in the background');
    expect(within(left).getByText(LOOP)).toBeInTheDocument();
    expect(within(left).getByText(`Output: ${OUTPUT}/b_loop.output`)).toBeInTheDocument();
    expect(left).not.toHaveTextContent(SERVER);
    expect(
      within(screen.getByRole('region', { name: 'Run 1' })).queryByRole('region', {
        name: 'Commands started in the background',
      }),
    ).not.toBeInTheDocument();

    fireEvent.click(within(left).getByRole('button', { name: 'Open terminal' }));

    const workspace = screen.getByRole('region', { name: 'Task workspace' });
    const views = within(workspace).getByRole('tablist', { name: 'Workspace views' });
    expect(within(views).getByRole('tab', { name: 'Terminal' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });
});
