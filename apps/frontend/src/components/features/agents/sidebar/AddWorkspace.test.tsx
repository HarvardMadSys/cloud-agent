// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useRef, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import {
  createGitHubRepository,
  getAgentConfig,
  listRepoBranches,
  type AgentConfigApi,
} from '@/lib/api/agents';
import { AddWorkspace } from './AddWorkspace';
import { agentConfig } from '@/test/connectionConfig';

/**
 * Another popup that opens while the workspace panel is still open, and gives focus to nothing: the
 * panel closes when focus goes elsewhere.
 */
function OtherPopup() {
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  useTopLayerEscape(open, () => setOpen(false), trigger);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Other
      </button>
      {open ? <div role="menu" aria-label="Other menu" /> : null}
    </>
  );
}
vi.mock('@/lib/api/agents', () => ({
  createGitHubRepository: vi.fn(),
  getAgentConfig: vi.fn(),
  listRepoBranches: vi.fn(),
}));
vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return { useT: () => (key: Parameters<typeof translate>[1]) => translate('en', key) };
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
describe('add workspace picker', () => {
  it('says that repositories may be missing while GitHub cannot be reached, and reads again', async () => {
    vi.mocked(getAgentConfig)
      .mockResolvedValueOnce({ ...config(['owner/repo']), repos_incomplete: true })
      .mockResolvedValue(config());
    render(<AddWorkspace userId="alice" existing={[]} onSelect={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    expect(await screen.findByRole('button', { name: 'owner/repo' })).toBeInTheDocument();
    expect(screen.getByText('GitHub cannot be reached')).toBeInTheDocument();
    const retry = screen.getByRole('button', { name: 'Retry' });
    retry.focus();
    fireEvent.click(retry);
    // The list and the button stay while it reads, and the focus goes back to the search after.
    expect(screen.getByRole('button', { name: 'owner/repo' })).toBeInTheDocument();
    expect(retry).toHaveFocus();
    expect(retry).toHaveAttribute('aria-disabled', 'true');
    expect(await screen.findByRole('button', { name: 'owner/empty' })).toBeInTheDocument();
    expect(getAgentConfig).toHaveBeenLastCalledWith({ retry: true });
    expect(screen.queryByText('GitHub cannot be reached')).toBeNull();
    expect(screen.getByRole('textbox', { name: 'Search repositories…' })).toHaveFocus();
  });

  it('says that the repositories are still being read, and looks again by itself', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.mocked(getAgentConfig)
        .mockResolvedValueOnce({
          ...config(['owner/repo']),
          repos_incomplete: true,
          repos_reading: true,
        })
        .mockResolvedValue(config());
      render(<AddWorkspace userId="alice" existing={[]} onSelect={vi.fn()} />);
      fireEvent.click(screen.getByRole('button', { name: 'New project' }));
      expect(await screen.findByText('Still reading your repositories…')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
      await act(async () => vi.advanceTimersByTimeAsync(3_000));
      expect(await screen.findByRole('button', { name: 'owner/empty' })).toBeInTheDocument();
      await act(async () => vi.advanceTimersByTimeAsync(9_000));
      expect(getAgentConfig).toHaveBeenCalledTimes(2);
      expect(screen.queryByText('Still reading your repositories…')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('keeps the list when a later look fails, and says so once several have', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const look = () => act(async () => vi.advanceTimersByTimeAsync(3_000));
    try {
      vi.mocked(getAgentConfig)
        .mockResolvedValueOnce({
          ...config(['owner/repo']),
          repos_incomplete: true,
          repos_reading: true,
        })
        .mockRejectedValue(new Error('Unavailable'));
      render(<AddWorkspace userId="alice" existing={[]} onSelect={vi.fn()} />);
      fireEvent.click(screen.getByRole('button', { name: 'New project' }));
      const reading = await screen.findByText('Still reading your repositories…');
      await look();
      await look();
      expect(getAgentConfig).toHaveBeenCalledTimes(3);
      expect(reading).toBeInTheDocument();
      expect(screen.queryByRole('alert')).toBeNull();
      await look();
      expect(await screen.findByRole('alert')).toHaveTextContent('Unavailable');
      expect(screen.getByRole('button', { name: 'owner/repo' })).toBeInTheDocument();
      expect(screen.queryByText('Still reading your repositories…')).toBeNull();
      await look();
      expect(getAgentConfig).toHaveBeenCalledTimes(4);
    } finally {
      vi.useRealTimers();
    }
  });

  it('creates and adds a repository before any conversation, including when GitHub has no repositories', async () => {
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
    // The dialog focuses its field from an effect that can land after the
    // field is first found, on a loaded runner (CI 2026-10-21).
    await waitFor(() => expect(name).toHaveFocus());
    fireEvent.change(name, { target: { value: 'new-repo' } });
    fireEvent.submit(dialog.querySelector('form')!);
    await waitFor(() => expect(select).toHaveBeenCalledExactlyOnceWith('owner/new-repo'));
    expect(createGitHubRepository).toHaveBeenCalledExactlyOnceWith({
      name: 'new-repo',
      private: true,
    });
    expect(getAgentConfig).toHaveBeenLastCalledWith({ fresh: true });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'New project' })).toHaveFocus();
  });

  it('lazily searches accessible repositories, deduplicates them and returns focus on selection', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config(['owner/repo', 'owner/empty', 'owner/empty']),
    );
    const select = vi.fn();
    render(<AddWorkspace userId="alice" existing={['owner/repo']} onSelect={select} />);
    expect(getAgentConfig).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    await screen.findByRole('button', { name: 'owner/repo · Already added' });
    expect(screen.getAllByRole('button', { name: 'owner/empty' })).toHaveLength(1);
    const input = screen.getByRole('textbox', { name: 'Search repositories…' });
    expect(input).toHaveFocus();
    fireEvent.change(input, { target: { value: 'EMPTY' } });
    expect(screen.queryByTitle('owner/repo')).not.toBeInTheDocument();
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(screen.getByRole('button', { name: 'owner/empty' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'owner/empty' }));
    expect(select).toHaveBeenCalledExactlyOnceWith('owner/empty');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'New project' })).toHaveFocus();
  });
  it('moves through the repositories with the arrows, Home and End, and back to the search field', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config(['owner/a', 'owner/b', 'owner/c']));
    render(<AddWorkspace userId="alice" existing={[]} onSelect={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    await screen.findByTitle('owner/a');
    const input = screen.getByRole('textbox');
    const press = (key: string, more = {}) =>
      fireEvent.keyDown(document.activeElement!, { key, ...more });
    // The caret's own keys, and those of an input method's list of words.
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
  });
  it('does not accept an arbitrary repository and closes on Escape or outside click', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    const select = vi.fn();
    render(<AddWorkspace userId="alice" existing={[]} onSelect={select} />);
    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    await screen.findByTitle('owner/repo');
    const input = screen.getByRole('textbox');
    fireEvent.change(input, { target: { value: 'unauthorized/private' } });
    expect(screen.getByText('No matching repositories.')).toBeInTheDocument();
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(select).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    await screen.findByTitle('owner/repo');
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('leaves Escape to a popup opened above it, then closes on the next Escape', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    render(
      <>
        <AddWorkspace userId="alice" existing={[]} onSelect={vi.fn()} />
        <OtherPopup />
      </>,
    );
    const trigger = screen.getByRole('button', { name: 'New project' });
    fireEvent.click(trigger);
    await screen.findByTitle('owner/repo');
    // A click event alone sends no pointerdown and moves no focus, so the workspace panel stays
    // open beneath it.
    fireEvent.click(screen.getByRole('button', { name: 'Other' }));
    expect(screen.getByRole('menu', { name: 'Other menu' })).toBeInTheDocument();

    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    expect(screen.queryByRole('menu', { name: 'Other menu' })).not.toBeInTheDocument();
    expect(screen.getByRole('dialog', { name: 'New project' })).toBeInTheDocument();

    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('closes when Tab leaves its last control or Shift+Tab its first, resuming from its button', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    render(<AddWorkspace userId="alice" existing={[]} onSelect={vi.fn()} />);
    const trigger = screen.getByRole('button', { name: 'New project' });
    fireEvent.click(trigger);
    const last = await screen.findByRole('button', { name: 'Create repository' });
    const input = screen.getByRole('textbox', { name: 'Search repositories…' });
    expect(fireEvent.keyDown(input, { key: 'Tab' })).toBe(true);
    expect(fireEvent.keyDown(input, { key: 'Tab', shiftKey: true })).toBe(true);
    expect(screen.getByRole('dialog', { name: 'New project' })).toBeInTheDocument();

    last.focus();
    expect(fireEvent.keyDown(last, { key: 'Tab' })).toBe(true);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();

    fireEvent.click(trigger);
    const first = await screen.findByRole('button', { name: 'Close project picker' });
    first.focus();
    expect(fireEvent.keyDown(first, { key: 'Tab', shiftKey: true })).toBe(false);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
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
