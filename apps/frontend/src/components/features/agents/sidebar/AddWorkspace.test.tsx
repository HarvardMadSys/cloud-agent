// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  createGitHubRepository,
  getAgentConfig,
  listRepoBranches,
  type AgentConfigApi,
} from '@/lib/api/agents';
import { createNamedProject } from '@/lib/api/projects';
import { namedProjectKey } from '@/lib/temporaryWorkspace';
import { AddWorkspace } from './AddWorkspace';
import { agentConfig } from '@/test/connectionConfig';

vi.mock('@/lib/api/agents', () => ({
  createGitHubRepository: vi.fn(),
  getAgentConfig: vi.fn(),
  listRepoBranches: vi.fn(),
}));
vi.mock('@/lib/api/projects', () => ({
  createNamedProject: vi.fn(),
  updateNamedProject: vi.fn(),
  getNamedProjectEnvironment: vi.fn(),
  saveNamedProjectEnvironment: vi.fn(),
}));
vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return {
    useT: () => (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
      translate('en', key, vars),
  };
});

const config = (repos = ['owner/repo', 'owner/empty']): AgentConfigApi =>
  agentConfig({
    repos,
    github_connected: true,
    github_install_url: null,
    runtimes: [],
  });

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('add workspace project dialog', () => {
  it('creates a new GitHub repository inside Create Project and adds it on confirm', async () => {
    vi.mocked(getAgentConfig)
      .mockResolvedValueOnce(config([]))
      .mockResolvedValue(config(['owner/new-repo']));
    vi.mocked(createGitHubRepository).mockResolvedValue({
      repo: 'owner/new-repo',
      web_url: 'https://github.com/owner/new-repo',
      accessible: true,
      default_branch: 'main',
    });
    vi.mocked(listRepoBranches).mockResolvedValue({
      default: 'main',
      branches: ['main'],
      truncated: false,
    });
    const select = vi.fn();
    render(<AddWorkspace userId="alice" existing={[]} onSelect={select} />);

    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Create repository' }));
    const name = await screen.findByRole('textbox', { name: 'Repository name' });
    const dialog = screen.getByRole('dialog', { name: 'Create repository' });
    await waitFor(() => expect(name).toHaveFocus());
    fireEvent.change(name, { target: { value: 'new-repo' } });
    fireEvent.submit(dialog.querySelector('form')!);

    await screen.findByRole('button', { name: 'Add Repository' });
    expect(createGitHubRepository).toHaveBeenCalledExactlyOnceWith({
      name: 'new-repo',
      private: true,
    });
    expect(getAgentConfig).toHaveBeenLastCalledWith({ fresh: true });

    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));
    await waitFor(() => expect(select).toHaveBeenCalledExactlyOnceWith('owner/new-repo'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'New project' })).toHaveFocus();
  });

  it('lazily loads repositories, supports 1-repo selection and progressive multi-repo creation', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config(['owner/repo', 'owner/empty', 'owner/empty']),
    );
    vi.mocked(createNamedProject).mockResolvedValue({
      id: 'aproj_1111222233334444',
      name: 'empty + repo',
      revision: 1,
      repositories: [
        { repo: 'owner/empty', mount_path: 'empty', ordinal: 0 },
        { repo: 'owner/repo', mount_path: 'repo', ordinal: 1 },
      ],
      task_count: 0,
      active_count: 0,
      last_activity_at: null,
      created_at: null,
      updated_at: null,
    });
    const select = vi.fn();
    render(<AddWorkspace userId="alice" existing={['owner/repo']} onSelect={select} />);
    expect(getAgentConfig).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    await screen.findByRole('button', { name: 'owner/repo · Already added' });
    expect(screen.getAllByRole('button', { name: 'owner/empty' })).toHaveLength(1);

    const input = screen.getByRole('searchbox', { name: 'Search repositories…' });
    await waitFor(() => expect(input).toHaveFocus());
    fireEvent.change(input, { target: { value: 'EMPTY' } });
    expect(screen.queryByTitle('owner/repo')).not.toBeInTheDocument();
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(screen.getByRole('button', { name: 'owner/empty' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'owner/empty' }));

    // 1 repo added -> single-repo card with + Add Repository
    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));
    expect(select).toHaveBeenCalledExactlyOnceWith('owner/empty');
    expect(createNamedProject).not.toHaveBeenCalled();

    // Reopen and add 2 repos -> automatically creates a multi-repo Named Project
    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    fireEvent.click(await screen.findByRole('button', { name: 'owner/empty' }));
    fireEvent.click(screen.getByRole('button', { name: 'Add Repository' }));
    fireEvent.click(screen.getByRole('button', { name: 'owner/repo' }));
    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));

    await waitFor(() =>
      expect(createNamedProject).toHaveBeenCalledWith({
        name: 'empty + repo',
        repositories: [{ repo: 'owner/empty' }, { repo: 'owner/repo' }],
      }),
    );
    expect(select).toHaveBeenLastCalledWith(namedProjectKey('aproj_1111222233334444'));
  });

  it('moves through repositories with arrows, Home and End, and closes on Escape', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config(['owner/a', 'owner/b', 'owner/c']));
    render(<AddWorkspace userId="alice" existing={[]} onSelect={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    await screen.findByTitle('owner/a');
    const input = screen.getByRole('searchbox', { name: 'Search repositories…' });
    await waitFor(() => expect(input).toHaveFocus());

    const press = (key: string, more = {}) =>
      fireEvent.keyDown(document.activeElement!, { key, ...more });
    expect(press('End')).toBe(true);
    expect(press('ArrowDown', { keyCode: 229 })).toBe(true);
    expect(input).toHaveFocus();
    press('ArrowDown');
    expect(screen.getByTitle('owner/a')).toHaveFocus();
    press('End');
    expect(screen.getByTitle('owner/c')).toHaveFocus();
    press('ArrowDown');
    expect(screen.getByTitle('owner/c')).toHaveFocus();
    press('Home');
    expect(screen.getByTitle('owner/a')).toHaveFocus();
    press('ArrowUp');
    expect(input).toHaveFocus();

    fireEvent.keyDown(input, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'New project' })).toHaveFocus();
  });

  it('retries errors and directs disconnected accounts to repository integrations', async () => {
    vi.mocked(getAgentConfig)
      .mockRejectedValueOnce(new Error('Unavailable'))
      .mockResolvedValueOnce({ ...config(), github_connected: false });
    render(<AddWorkspace userId="alice" existing={[]} onSelect={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('link', { name: 'Manage repository access' })).toHaveAttribute(
      'href',
      '/settings/integrations',
    );
    expect(screen.queryByTitle('owner/repo')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Create repository' })).not.toBeInTheDocument();
  });

  it("hides another owner's pending response and disables anonymous additions", async () => {
    let finish!: (value: AgentConfigApi) => void;
    vi.mocked(getAgentConfig)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finish = resolve;
          }),
      )
      .mockResolvedValueOnce(config(['bob/repo']));
    const { rerender } = render(<AddWorkspace userId="alice" existing={[]} onSelect={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    rerender(<AddWorkspace userId="bob" existing={[]} onSelect={vi.fn()} />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await act(async () => finish(config(['alice/private'])));
    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    await screen.findByTitle('bob/repo');
    expect(screen.queryByTitle('alice/private')).not.toBeInTheDocument();
    rerender(<AddWorkspace existing={[]} onSelect={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'New project' })).toBeDisabled();
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});
