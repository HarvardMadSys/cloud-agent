// @vitest-environment jsdom
import { conversationOf, settledTurn } from '@/test/jobDetailPage';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getAgentJobGit } from '@/lib/api/agents';
import { call, text, turnLog } from '@/test/trajectories';
import { gitView } from '@/test/workspace';
import { JobDetail } from './JobDetail';

vi.mocked(getAgentJobGit).mockResolvedValue(gitView({ branch: 'agent/loop-thread' }));

const LOOP = 'for i in $(seq 1 10); do echo "tick $i"; sleep 60; done';
const SERVER = 'npm run dev';
const OUTPUT = '/tmp/claude-11001/-workspace/5d0e/tasks';

const EARLIER = settledTurn('history-turn', 1, { thread_id: 'loop-thread' });
const NEWEST = settledTurn('current-turn', 2, { thread_id: 'loop-thread' });

/** `Bash` run in the background, as Claude Code 2.1.337 answers it. */
function startedInBackground(taskId: string, command: string) {
  const path = `${OUTPUT}/${taskId}.output`;
  return [
    call(
      'Bash',
      { command, run_in_background: true },
      `Command running in background with ID: ${taskId}. Output is being written to: ${path}`,
      {
        state: 'open',
        facts: { returned_ms: 40 },
        data: { structured_output: { backgroundTaskId: taskId, backgroundOutputPath: path } },
      },
    ),
    text("It's running in the background. I'll say done when it ends."),
  ];
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(cleanup);

describe('a turn that ended with a command in the background', () => {
  it('says so under the turn and opens the Terminal from there', () => {
    const attempts = [
      turnLog(EARLIER, startedInBackground('b_server', SERVER)),
      turnLog(NEWEST, startedInBackground('b_loop', LOOP)),
    ];
    render(<JobDetail {...conversationOf([EARLIER, NEWEST], attempts)} userId="loop-owner" />);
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
