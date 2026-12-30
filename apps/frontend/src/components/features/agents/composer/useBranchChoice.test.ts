// @vitest-environment jsdom

import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { listRepoBranches, type AgentConfigApi, type RepoBranchesApi } from '@/lib/api/agents';
import { agentConfig } from '@/test/connectionConfig';
import { deferred } from '@/test/deferred';
import { namedProjectKey } from '@/lib/temporaryWorkspace';
import { useBranchChoice } from './useBranchChoice';

vi.mock('@/lib/api/agents', () => ({ listRepoBranches: vi.fn() }));

// A block body: a function returned from beforeEach would run as its teardown.
beforeEach(() => {
  vi.mocked(listRepoBranches).mockReset();
});
afterEach(cleanup);

const CONNECTED = agentConfig({ repos: ['owner/a', 'owner/b'], github_connected: true });

interface Props {
  repo: string;
  temporary?: boolean;
  config?: AgentConfigApi | null;
  draft?: { repo: string; branch: string } | null;
}

function renderBranches(initial: Props, draft: Props['draft'] = null) {
  return renderHook(
    (props: Props) =>
      useBranchChoice({
        repo: props.repo,
        temporary: props.temporary ?? false,
        config: props.config === undefined ? CONNECTED : props.config,
        draft: props.draft === undefined ? draft : props.draft,
      }),
    { initialProps: initial },
  );
}

/** What the picker shows as it is first drawn, before the list is asked for. */
function firstDrawn(draft: Props['draft'] = null) {
  const drawn: ReturnType<typeof useBranchChoice>[] = [];
  vi.mocked(listRepoBranches).mockReturnValue(new Promise(() => {}));
  renderHook(() => {
    const choice = useBranchChoice({
      repo: 'owner/a',
      temporary: false,
      config: CONNECTED,
      draft,
    });
    drawn.push(choice);
  });
  return drawn[0];
}

describe('useBranchChoice', () => {
  it('starts from the draft’s branch, with no list read yet', () => {
    expect(firstDrawn({ repo: 'owner/a', branch: 'dev' })).toMatchObject({
      branches: [],
      branch: 'dev',
      branchOptionsRepo: null,
    });
    expect(firstDrawn().branch).toBe('');
  });

  it('reads nothing without one repository, for a temporary workspace, or without GitHub', () => {
    renderBranches({ repo: '' }, { repo: 'owner/a', branch: 'dev' });
    renderBranches({ repo: 'owner/a', temporary: true });
    renderBranches({ repo: namedProjectKey('proj_1') });
    renderBranches({ repo: 'owner/a', config: null });
    renderBranches({ repo: 'owner/a', config: { ...CONNECTED, github_connected: false } });
    expect(listRepoBranches).not.toHaveBeenCalled();
  });

  it('drops the drafted branch at once when there is nothing to read', () => {
    const hook = renderBranches({ repo: '' }, { repo: 'owner/a', branch: 'dev' });
    expect(hook.result.current.branch).toBe('');
  });

  it('chooses the repository’s default branch', async () => {
    vi.mocked(listRepoBranches).mockResolvedValue({
      default: 'dev',
      branches: ['main', 'dev'],
      truncated: false,
    });
    const hook = renderBranches({ repo: 'owner/a' });
    await waitFor(() => expect(hook.result.current.branchOptionsRepo).toBe('owner/a'));
    expect(listRepoBranches).toHaveBeenCalledWith('owner/a');
    expect(hook.result.current).toMatchObject({ branches: ['main', 'dev'], branch: 'dev' });
  });

  it('puts back the draft’s branch for the draft’s repository, when it is still there', async () => {
    vi.mocked(listRepoBranches).mockResolvedValue({
      default: 'dev',
      branches: ['main', 'dev'],
      truncated: false,
    });
    const kept = renderBranches({ repo: 'owner/a' }, { repo: 'owner/a', branch: 'main' });
    await waitFor(() => expect(kept.result.current.branch).toBe('main'));
    const gone = renderBranches({ repo: 'owner/a' }, { repo: 'owner/a', branch: 'old' });
    await waitFor(() => expect(gone.result.current.branchOptionsRepo).toBe('owner/a'));
    expect(gone.result.current.branch).toBe('dev');
    const other = renderBranches({ repo: 'owner/b' }, { repo: 'owner/a', branch: 'main' });
    await waitFor(() => expect(other.result.current.branchOptionsRepo).toBe('owner/b'));
    expect(other.result.current.branch).toBe('dev');
  });

  it('keeps an earlier choice that a list cut short leaves out', async () => {
    vi.mocked(listRepoBranches).mockResolvedValue({
      default: 'dev',
      branches: ['dev', 'main'],
      truncated: true,
    });
    const drafted = renderBranches({ repo: 'owner/a' }, { repo: 'owner/a', branch: 'zebra' });
    await waitFor(() => expect(drafted.result.current.branchOptionsRepo).toBe('owner/a'));
    expect(drafted.result.current).toMatchObject({
      branches: ['dev', 'main', 'zebra'],
      branch: 'zebra',
      truncated: true,
    });
    const fresh = renderBranches({ repo: 'owner/a' });
    await waitFor(() => expect(fresh.result.current.branchOptionsRepo).toBe('owner/a'));
    expect(fresh.result.current).toMatchObject({ branches: ['dev', 'main'], branch: 'dev' });
  });

  it('keeps a pick while the list is read again, and forgets it once another repository was chosen', async () => {
    vi.mocked(listRepoBranches).mockResolvedValue({
      default: 'dev',
      branches: ['main', 'dev'],
      truncated: false,
    });
    const hook = renderBranches({ repo: 'owner/a' });
    await waitFor(() => expect(hook.result.current.branch).toBe('dev'));
    act(() => hook.result.current.pickBranch('main'));
    expect(hook.result.current).toMatchObject({ branch: 'main', savedBranch: 'main' });
    hook.rerender({ repo: 'owner/a', config: null });
    hook.rerender({ repo: 'owner/a' });
    await waitFor(() => expect(hook.result.current.branch).toBe('main'));

    hook.rerender({ repo: 'owner/b' });
    await waitFor(() => expect(hook.result.current.branchOptionsRepo).toBe('owner/b'));
    hook.rerender({ repo: 'owner/a' });
    await waitFor(() => expect(hook.result.current.branchOptionsRepo).toBe('owner/a'));
    expect(hook.result.current).toMatchObject({ branch: 'dev', savedBranch: '' });
  });

  it('says that the list was cut short only for the repository it was read for', async () => {
    vi.mocked(listRepoBranches)
      .mockResolvedValueOnce({ default: 'dev', branches: ['dev'], truncated: true })
      .mockResolvedValueOnce({ default: 'main', branches: ['main'], truncated: false });
    const hook = renderBranches({ repo: 'owner/a' });
    await waitFor(() => expect(hook.result.current.truncated).toBe(true));
    hook.rerender({ repo: 'owner/b' });
    expect(hook.result.current.truncated).toBe(false);
    await waitFor(() => expect(hook.result.current.branch).toBe('main'));
    expect(hook.result.current.truncated).toBe(false);
  });

  it('falls back to the first branch, then to none, without a default', async () => {
    vi.mocked(listRepoBranches).mockResolvedValueOnce({
      default: null,
      branches: ['x', 'y'],
      truncated: false,
    });
    const first = renderBranches({ repo: 'owner/a' });
    await waitFor(() => expect(first.result.current.branch).toBe('x'));
    vi.mocked(listRepoBranches).mockResolvedValueOnce({
      default: null,
      branches: [],
      truncated: false,
    });
    const none = renderBranches({ repo: 'owner/a' });
    await waitFor(() => expect(none.result.current.branchOptionsRepo).toBe('owner/a'));
    expect(none.result.current.branch).toBe('');
  });

  it('runs on the repository’s own default when the list cannot be read', async () => {
    vi.mocked(listRepoBranches).mockRejectedValue(new Error('down'));
    const hook = renderBranches({ repo: 'owner/a' }, { repo: 'owner/a', branch: 'dev' });
    await waitFor(() => expect(hook.result.current.branchOptionsRepo).toBe('owner/a'));
    expect(hook.result.current).toMatchObject({ branches: [], branch: '' });
  });

  it('drops the last repository’s branches at once and ignores its late answer', async () => {
    const late = deferred<RepoBranchesApi>();
    vi.mocked(listRepoBranches)
      .mockResolvedValueOnce({ default: 'release', branches: ['release'], truncated: false })
      .mockReturnValueOnce(late.promise)
      .mockReturnValueOnce(new Promise(() => {}));
    const hook = renderBranches({ repo: 'owner/a' });
    await waitFor(() => expect(hook.result.current.branch).toBe('release'));

    hook.rerender({ repo: 'owner/b' });
    expect(hook.result.current).toMatchObject({
      branches: [],
      branch: '',
      branchOptionsRepo: null,
    });
    hook.rerender({ repo: 'owner/a' });
    await act(async () => late.resolve({ default: 'main', branches: ['main'], truncated: false }));
    expect(hook.result.current).toMatchObject({
      branches: [],
      branch: '',
      branchOptionsRepo: null,
    });
  });

  it('ignores a late failure for a repository no longer chosen', async () => {
    const late = deferred<RepoBranchesApi>();
    vi.mocked(listRepoBranches)
      .mockReturnValueOnce(late.promise)
      .mockReturnValueOnce(new Promise(() => {}));
    const hook = renderBranches({ repo: 'owner/a' });
    hook.rerender({ repo: 'owner/b' });
    await act(async () => late.reject(new Error('down')));
    expect(hook.result.current.branchOptionsRepo).toBeNull();
  });

  it('stops listening when unmounted', async () => {
    const late = deferred<RepoBranchesApi>();
    vi.mocked(listRepoBranches).mockReturnValueOnce(late.promise);
    const hook = renderBranches({ repo: 'owner/a' });
    const before = hook.result.current;
    hook.unmount();
    await act(async () => late.resolve({ default: 'main', branches: ['main'], truncated: false }));
    expect(hook.result.current).toBe(before);
  });
});
