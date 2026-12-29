// @vitest-environment jsdom
import { stopAnswer } from '@/test/stopAnswer';
import { answerQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { cancelAgentJob, getAgentJobFiles } from '@/lib/api/agents';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { JobDetail } from './JobDetail';
import { workspaceDirectory } from '@/test/workspace';

answerQueue('ajob_full', 'running');

/** A run still working, so an Escape that reaches the page would stop it. */
const RUNNING = displayJob({
  id: 'ajob_full',
  title: 'Write the schema notes',
  prompt: 'Write the schema notes',
  state: 'running',
});

beforeEach(() => {
  vi.mocked(cancelAgentJob).mockReset().mockResolvedValue(stopAnswer('ajob_full'));
  vi.mocked(getAgentJobFiles).mockReset().mockResolvedValue(workspaceDirectory());
});

afterEach(() => {
  cleanup();
  localStorage.clear();
});

function openWorkspace() {
  render(<JobDetail job={RUNNING} />);
  fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
  return screen.getByRole('region', { name: 'Task workspace' });
}

function showFiles(workspace: HTMLElement) {
  const views = within(workspace).getByRole('tablist', { name: 'Workspace views' });
  fireEvent.click(within(views).getByRole('tab', { name: 'Files' }));
}

describe('the workspace in full screen', () => {
  it('takes the whole window, and gives the page back from the same button', () => {
    const workspace = openWorkspace();
    expect(workspace).not.toHaveAttribute('data-full-screen');
    expect(screen.getByRole('separator', { name: 'Resize workspace' })).toBeInTheDocument();

    fireEvent.click(within(workspace).getByRole('button', { name: 'Full screen' }));

    expect(workspace).toHaveAttribute('data-full-screen', 'true');
    expect(workspace).toHaveClass('fixed', 'inset-x-0', 'top-view-t', 'bottom-view-b');
    expect(workspace).not.toHaveClass('lg:w-[var(--job-workspace-width)]');
    expect(screen.queryByRole('separator', { name: 'Resize workspace' })).not.toBeInTheDocument();
    const exit = within(workspace).getByRole('button', { name: 'Exit full screen' });
    expect(exit).toHaveAttribute('title', 'Exit full screen · Esc');

    exit.focus();
    fireEvent.click(exit);

    expect(workspace).not.toHaveAttribute('data-full-screen');
    expect(workspace).not.toHaveClass('fixed');
    expect(screen.getByRole('separator', { name: 'Resize workspace' })).toBeInTheDocument();
    // The same button, kept: the panels inside were not rebuilt.
    expect(within(workspace).getByRole('button', { name: 'Full screen' })).toBe(exit);
    expect(exit).toHaveFocus();
  });

  it('leaves full screen on Escape, which then stops nothing', async () => {
    const workspace = openWorkspace();
    showFiles(workspace);
    fireEvent.click(within(workspace).getByRole('button', { name: 'Full screen' }));
    const pathBox = await within(workspace).findByRole('textbox', {
      name: 'Repository-relative file or folder path',
    });

    pathBox.focus();
    fireEvent.keyDown(pathBox, { key: 'Escape' });
    expect(workspace).toHaveAttribute('data-full-screen', 'true');

    // Held down, the key repeats; only its first press counts.
    fireEvent.keyDown(workspace, { key: 'Escape', repeat: true });
    expect(workspace).toHaveAttribute('data-full-screen', 'true');

    workspace.focus();
    fireEvent.keyDown(workspace, { key: 'Escape' });
    expect(workspace).not.toHaveAttribute('data-full-screen');

    // The run's own Escape never saw the key that left full screen.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it('lets the Files pane fill its panel, beside the conversation and in full screen', async () => {
    const workspace = openWorkspace();
    showFiles(workspace);
    const files = await within(workspace).findByLabelText('Workspace files');
    expect(files).toHaveClass('h-full');
    expect(files).not.toHaveClass('h-[36rem]', 'rounded-xl', 'border');

    fireEvent.click(within(workspace).getByRole('button', { name: 'Full screen' }));

    expect(files).toHaveClass('h-full');
    expect(files).not.toHaveClass('h-[36rem]', 'rounded-xl', 'border');
  });

  it('stays while another tab is chosen', () => {
    const workspace = openWorkspace();
    fireEvent.click(within(workspace).getByRole('button', { name: 'Full screen' }));
    const terminal = within(workspace).getByRole('tab', { name: 'Terminal' });
    expect(terminal).toHaveAttribute('aria-selected', 'false');
    fireEvent.click(terminal);
    expect(terminal).toHaveAttribute('aria-selected', 'true');
    expect(workspace).toHaveAttribute('data-full-screen', 'true');
  });

  it('ends with the workspace, so it opens again beside the conversation', async () => {
    const workspace = openWorkspace();
    fireEvent.click(within(workspace).getByRole('button', { name: 'Full screen' }));

    fireEvent.click(within(workspace).getByRole('button', { name: 'Close sidebar' }));

    await waitFor(() => expect(workspace).not.toBeVisible());
    expect(workspace).not.toHaveAttribute('data-full-screen');
    fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
    expect(screen.getByRole('region', { name: 'Task workspace' })).not.toHaveAttribute(
      'data-full-screen',
    );
    expect(
      within(screen.getByRole('region', { name: 'Task workspace' })).getByRole('button', {
        name: 'Full screen',
      }),
    ).toBeInTheDocument();
  });
});

describe('the workspace beside the conversation', () => {
  it('closes on Escape before the run could stop, and gives focus back to its button', async () => {
    render(<JobDetail job={RUNNING} />);
    const toggle = screen.getByRole('button', { name: 'Open workspace' });
    toggle.focus();
    fireEvent.click(toggle);
    const workspace = screen.getByRole('region', { name: 'Task workspace' });
    const git = within(workspace).getByRole('tab', { name: /^Git/ });
    git.focus();
    fireEvent.keyDown(git, { key: 'Escape' });

    expect(workspace).toHaveAttribute('hidden');
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Open workspace' })).toHaveFocus(),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(cancelAgentJob).not.toHaveBeenCalled();

    fireEvent.keyDown(screen.getByRole('button', { name: 'Open workspace' }), { key: 'Escape' });
    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledTimes(1));
  });

  it('opens on Files, not Git, for a conversation without a repository', async () => {
    const scratch = { ...RUNNING, threadId: 'ajob_scratch', repo: TEMPORARY_WORKSPACE };
    render(<JobDetail job={scratch} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
    const workspace = screen.getByRole('region', { name: 'Task workspace' });

    const views = within(workspace).getByRole('tablist', { name: 'Workspace views' });
    expect(within(views).getByRole('tab', { name: 'Files' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(await within(workspace).findByText('No files yet')).toBeVisible();
    expect(within(workspace).queryByLabelText('Git workspace')).not.toBeInTheDocument();
  });
});
