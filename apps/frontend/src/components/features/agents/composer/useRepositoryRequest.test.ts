// @vitest-environment jsdom

import { cleanup, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentConfigApi } from '@/lib/api/agents';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { agentConfig } from '@/test/connectionConfig';
import { useRepositoryRequest } from './useRepositoryRequest';

afterEach(cleanup);

const CONNECTED = agentConfig({
  repos: ['owner/a', 'owner/b'],
  runtimes: ['claude-code', 'codex'],
  github_connected: true,
});

interface Props {
  initialRepo?: string;
  config: AgentConfigApi | null;
  draft: { task: string; repo: string; runtime: string } | null;
}

/** Renders the hook with recording setters; each call is logged in order. */
function renderRequest(props: Props) {
  const calls: unknown[][] = [];
  function record(name: string) {
    return (value: unknown) => {
      calls.push([name, value]);
    };
  }
  const setters = {
    setRuntime: vi.fn(record('runtime')),
    setRepo: vi.fn(record('repo')),
    setUnavailableRepo: vi.fn(record('unavailable')),
    setRepoPickerFromTask: vi.fn(record('pickerFromTask')),
    setRepoPickerOpen: vi.fn(record('pickerOpen')),
  };
  const hook = renderHook(
    ({ initialRepo, config, draft }: Props) =>
      useRepositoryRequest({ initialRepo, config, draft, ...setters }),
    { initialProps: props },
  );
  return { calls, rerender: hook.rerender };
}

describe('useRepositoryRequest', () => {
  it('chooses a requested temporary workspace once the config arrives, and only once', () => {
    const request = renderRequest({ initialRepo: TEMPORARY_WORKSPACE, config: null, draft: null });
    expect(request.calls).toEqual([]);
    request.rerender({ initialRepo: TEMPORARY_WORKSPACE, config: CONNECTED, draft: null });
    expect(request.calls).toEqual([
      ['repo', TEMPORARY_WORKSPACE],
      ['unavailable', null],
    ]);
    request.rerender({ initialRepo: TEMPORARY_WORKSPACE, config: { ...CONNECTED }, draft: null });
    expect(request.calls).toHaveLength(2);
  });

  it('chooses a requested temporary workspace while GitHub is disconnected', () => {
    const request = renderRequest({
      initialRepo: TEMPORARY_WORKSPACE,
      config: agentConfig({ github_connected: false }),
      draft: null,
    });
    expect(request.calls).toEqual([
      ['repo', TEMPORARY_WORKSPACE],
      ['unavailable', null],
    ]);
  });

  it('waits while there is no config or GitHub is not connected', () => {
    const request = renderRequest({ initialRepo: 'owner/a', config: null, draft: null });
    request.rerender({
      initialRepo: 'owner/a',
      config: agentConfig({ repos: [], github_connected: false }),
      draft: null,
    });
    expect(request.calls).toEqual([]);
  });

  it('chooses a requested repository on offer, once per request', () => {
    const request = renderRequest({ initialRepo: 'owner/a', config: CONNECTED, draft: null });
    expect(request.calls).toEqual([
      ['repo', 'owner/a'],
      ['unavailable', null],
    ]);
    request.rerender({ initialRepo: 'owner/a', config: { ...CONNECTED }, draft: null });
    expect(request.calls).toHaveLength(2);
    request.rerender({ initialRepo: 'owner/b', config: CONNECTED, draft: null });
    expect(request.calls.slice(2)).toEqual([
      ['repo', 'owner/b'],
      ['unavailable', null],
    ]);
  });

  it('clears the choice for plain New task, and names a request that is not on offer', () => {
    const plain = renderRequest({ config: CONNECTED, draft: null });
    expect(plain.calls).toEqual([
      ['repo', ''],
      ['unavailable', null],
    ]);
    const missing = renderRequest({ initialRepo: 'owner/gone', config: CONNECTED, draft: null });
    expect(missing.calls).toEqual([
      ['repo', ''],
      ['unavailable', 'owner/gone'],
    ]);
  });

  it('chooses the temporary workspace when GitHub gives the App no repository', () => {
    const request = renderRequest({
      initialRepo: 'owner/a',
      config: { ...CONNECTED, repos: [] },
      draft: { task: 'Fix it', repo: '', runtime: '' },
    });
    expect(request.calls).toEqual([
      ['repo', TEMPORARY_WORKSPACE],
      ['unavailable', 'owner/a'],
    ]);
  });

  it('puts back the draft’s agent and repository on the first request', () => {
    const request = renderRequest({
      config: CONNECTED,
      draft: { task: 'Fix it', repo: 'owner/b', runtime: 'codex' },
    });
    expect(request.calls).toEqual([
      ['runtime', 'codex'],
      ['repo', 'owner/b'],
      ['unavailable', null],
    ]);
  });

  it('puts back a drafted temporary workspace, and the draft’s repository when the link asks for it', () => {
    const temporary = renderRequest({
      config: CONNECTED,
      draft: { task: '', repo: TEMPORARY_WORKSPACE, runtime: '' },
    });
    expect(temporary.calls).toEqual([
      ['repo', TEMPORARY_WORKSPACE],
      ['unavailable', null],
    ]);
    const linked = renderRequest({
      initialRepo: 'owner/b',
      config: CONNECTED,
      draft: { task: '', repo: 'owner/b', runtime: 'gone' },
    });
    expect(linked.calls).toEqual([
      ['repo', 'owner/b'],
      ['unavailable', null],
    ]);
  });

  it('lets the link win over a draft for another repository, keeping the draft’s agent', () => {
    const request = renderRequest({
      initialRepo: 'owner/a',
      config: CONNECTED,
      draft: { task: '', repo: 'owner/b', runtime: 'codex' },
    });
    expect(request.calls).toEqual([
      ['runtime', 'codex'],
      ['repo', 'owner/a'],
      ['unavailable', null],
    ]);
  });

  it('asks where to run a drafted task whose repository is gone', () => {
    const request = renderRequest({
      config: CONNECTED,
      draft: { task: ' Fix it ', repo: 'owner/gone', runtime: '' },
    });
    expect(request.calls).toEqual([
      ['repo', ''],
      ['unavailable', null],
      ['pickerFromTask', true],
      ['pickerOpen', true],
    ]);
  });

  it('does not ask for an empty draft, nor after the first request', () => {
    const empty = renderRequest({
      config: CONNECTED,
      draft: { task: '  ', repo: '', runtime: '' },
    });
    expect(empty.calls).toEqual([
      ['repo', ''],
      ['unavailable', null],
    ]);
    const later = renderRequest({
      initialRepo: 'owner/a',
      config: CONNECTED,
      draft: { task: 'Fix it', repo: 'owner/a', runtime: '' },
    });
    later.rerender({
      initialRepo: 'owner/gone',
      config: CONNECTED,
      draft: { task: 'Fix it', repo: 'owner/a', runtime: '' },
    });
    expect(later.calls).toEqual([
      ['repo', 'owner/a'],
      ['unavailable', null],
      ['repo', ''],
      ['unavailable', 'owner/gone'],
    ]);
  });
});
