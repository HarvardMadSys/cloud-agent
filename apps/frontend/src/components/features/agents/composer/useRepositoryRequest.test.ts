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
  asked?: boolean;
  draft: { task: string; repo: string; runtime: string } | null;
  provisional?: boolean;
  chosen?: boolean;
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
    ({ initialRepo, ...rest }: Props) => useRepositoryRequest({ initialRepo, ...rest, ...setters }),
    {
      initialProps: props,
    },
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
      config: { ...CONNECTED, repos: [] },
      draft: { task: 'Fix it', repo: '', runtime: '' },
    });
    expect(request.calls).toEqual([
      ['repo', TEMPORARY_WORKSPACE],
      ['unavailable', null],
    ]);
  });

  it('chooses nothing in place of a repository asked for when GitHub gives the App none', () => {
    const request = renderRequest({
      initialRepo: 'owner/a',
      config: { ...CONNECTED, repos: [] },
      asked: true,
      draft: { task: 'Fix it', repo: '', runtime: '' },
    });
    expect(request.calls).toEqual([
      ['repo', ''],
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

describe('useRepositoryRequest under the last answer, before the read that confirms it', () => {
  const EARLY = { config: CONNECTED, draft: null, provisional: true };
  const GONE = { ...CONNECTED, repos: ['owner/b'] };

  it('chooses a repository on offer, and leaves it once confirmed', () => {
    const request = renderRequest({ ...EARLY, initialRepo: 'owner/a' });
    expect(request.calls).toEqual([
      ['repo', 'owner/a'],
      ['unavailable', null],
    ]);
    request.rerender({ initialRepo: 'owner/a', config: CONNECTED, draft: null });
    // The same choice again changes nothing; none is named unavailable.
    expect(request.calls.slice(2)).toEqual(request.calls.slice(0, 2));
  });

  it('says so when the confirmed config no longer offers it', () => {
    const request = renderRequest({ ...EARLY, initialRepo: 'owner/a' });
    request.rerender({ initialRepo: 'owner/a', config: GONE, draft: null });
    expect(request.calls.slice(2)).toEqual([
      ['repo', ''],
      ['unavailable', 'owner/a'],
    ]);
  });

  it('waits with a repository the last answer does not list: it may be new', () => {
    const request = renderRequest({ ...EARLY, config: GONE, initialRepo: 'owner/a' });
    expect(request.calls).toEqual([]);
    request.rerender({ initialRepo: 'owner/a', config: CONNECTED, draft: null });
    expect(request.calls).toEqual([
      ['repo', 'owner/a'],
      ['unavailable', null],
    ]);
  });

  it('keeps a repository chosen before the confirmation, on offer in the last answer or not', () => {
    for (const config of [CONNECTED, GONE]) {
      const request = renderRequest({ ...EARLY, config, initialRepo: 'owner/a' });
      const before = request.calls.length;
      request.rerender({
        initialRepo: 'owner/a',
        config: CONNECTED,
        draft: null,
        chosen: true,
      });
      expect(request.calls).toHaveLength(before);
    }
  });

  it('leaves the agent alone, which the owner may have changed since the draft was shown', () => {
    const draft = { task: '', repo: 'owner/a', runtime: 'codex' };
    const request = renderRequest({ ...EARLY, draft });
    request.rerender({ config: CONNECTED, draft });
    expect(request.calls.filter(([name]) => name === 'runtime')).toEqual([]);
  });

  it('asks where to run a drafted task as the page opens, and not over a reader who is writing', () => {
    const draft = { task: 'Fix it', repo: '', runtime: '' };
    const asks = (request: ReturnType<typeof renderRequest>) =>
      request.calls.filter(([name]) => name === 'pickerOpen').length;
    const opened = renderRequest({ ...EARLY, draft });
    expect(asks(opened)).toBe(1);
    opened.rerender({ config: CONNECTED, draft });
    expect(asks(opened)).toBe(1);

    const late = renderRequest({ ...EARLY, config: { ...CONNECTED, repos: [] }, draft });
    late.rerender({ config: CONNECTED, draft });
    expect(asks(late)).toBe(0);
  });
});
