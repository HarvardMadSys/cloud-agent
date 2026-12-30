// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentConfig,
  listAgentConversations,
  type AgentConfigApi,
  type AgentConversationApi,
  type AgentJobApi,
} from '@/lib/api/agents';

import { agentConfig, offering, providedSource } from '@/test/connectionConfig';

import { MODEL_CONNECTIONS_CHANGED } from '@/lib/api/modelConnectionEvents';
import { FirstRunProvider, firstRunSteps, useFirstRun, useFirstRunSteps } from './firstRun';

const nav = vi.hoisted(() => ({ pathname: '/' }));

vi.mock('next/navigation', () => ({ usePathname: () => nav.pathname }));

vi.mock('@/lib/api/agents', () => ({
  getAgentConfig: vi.fn(),
  listAgentConversations: vi.fn(),
}));

function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: [],
    runtimes: ['claude-code'],
    github_connected: false,
    github_install_url: '/agents/integrations',
    model_connections_enabled: false,
    ...overrides,
  });
}

function conversation(threadId: string): AgentConversationApi {
  return {
    job: { id: `job-${threadId}`, thread_id: threadId } as AgentJobApi,
    title: 'A task',
    archived: false,
    last_activity_at: null,
  };
}

function page(conversations: AgentConversationApi[]) {
  return { conversations, next_cursor: null };
}

function Reader({ name }: { name: string }) {
  const { newcomer, asking, onlyThreadId, step } = useFirstRun();
  return <p data-testid={name}>{JSON.stringify({ newcomer, asking, onlyThreadId, step })}</p>;
}

function app() {
  return (
    <FirstRunProvider userId="alice">
      <Reader name="sidebar" />
      <Reader name="page" />
    </FirstRunProvider>
  );
}

function Switch() {
  const { hidden, step, skip, show } = useFirstRun();
  return (
    <>
      <p data-testid="row">{JSON.stringify({ hidden, next: step?.next ?? null })}</p>
      <button type="button" onClick={skip}>
        Skip
      </button>
      <button type="button" onClick={show}>
        Show again
      </button>
    </>
  );
}

function withSwitch() {
  return (
    <FirstRunProvider userId="alice">
      <Reader name="page" />
      <Switch />
    </FirstRunProvider>
  );
}

function Steps() {
  const steps = useFirstRunSteps();
  return <p data-testid="steps">{JSON.stringify(steps)}</p>;
}

describe('FirstRunProvider', () => {
  beforeEach(() => {
    localStorage.clear();
    nav.pathname = '/';
    vi.mocked(listAgentConversations).mockReset();
    vi.mocked(getAgentConfig).mockReset();
    vi.mocked(getAgentConfig).mockResolvedValue(config());
  });

  afterEach(() => cleanup());

  it('asks once for every reader, and again on each page change, until the owner has two conversations', async () => {
    vi.mocked(listAgentConversations)
      .mockResolvedValueOnce(page([]))
      .mockResolvedValueOnce(page([conversation('thread_1')]))
      .mockResolvedValue(page([conversation('thread_2'), conversation('thread_1')]));
    const view = render(app());
    await waitFor(() => expect(screen.getByTestId('page')).toHaveTextContent('"newcomer":true'));
    await waitFor(() =>
      expect(screen.getByTestId('sidebar')).toHaveTextContent('"next":"task","done":0'),
    );
    expect(screen.getByTestId('sidebar')).toHaveTextContent('"newcomer":true');
    expect(screen.getByTestId('page')).toHaveTextContent(
      screen.getByTestId('sidebar').textContent ?? '',
    );
    // Archived conversations count: putting one away does not make its owner new.
    expect(listAgentConversations).toHaveBeenCalledTimes(1);
    expect(listAgentConversations).toHaveBeenCalledWith({ includeArchived: true, limit: 2 });

    nav.pathname = '/job-thread_1';
    view.rerender(app());
    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent('"onlyThreadId":"thread_1"'),
    );
    // The first task is done; the way to the owner's own code is not.
    expect(screen.getByTestId('sidebar')).toHaveTextContent('"next":"connect","done":1');

    nav.pathname = '/';
    view.rerender(app());
    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent('"onlyThreadId":null'),
    );
    expect(listAgentConversations).toHaveBeenCalledTimes(3);

    nav.pathname = '/job-thread_2';
    view.rerender(app());
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(listAgentConversations).toHaveBeenCalledTimes(3);
  });

  it('asks nothing more of an owner who has two conversations', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue(
      page([conversation('thread_2'), conversation('thread_1')]),
    );

    render(app());

    await waitFor(() => expect(screen.getByTestId('page')).toHaveTextContent('"asking":false'));
    expect(screen.getByTestId('page')).toHaveTextContent('"newcomer":false');
    expect(screen.getByTestId('page')).toHaveTextContent('"step":null');
    expect(getAgentConfig).not.toHaveBeenCalled();
  });

  it('keeps the answer it has when asking again fails', async () => {
    vi.mocked(listAgentConversations)
      .mockResolvedValueOnce(page([conversation('thread_1')]))
      .mockRejectedValue(new Error('offline'));
    const view = render(app());
    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent('"onlyThreadId":"thread_1"'),
    );

    nav.pathname = '/somewhere';
    view.rerender(app());
    await waitFor(() => expect(listAgentConversations).toHaveBeenCalledTimes(2));
    expect(screen.getByTestId('page')).toHaveTextContent('"onlyThreadId":"thread_1"');
  });

  it('remembers Skip for the account, and brings the row back on Show again', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue(page([]));
    const view = render(withSwitch());
    await waitFor(() =>
      expect(screen.getByTestId('row')).toHaveTextContent('{"hidden":false,"next":"task"}'),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Skip' }));
    expect(screen.getByTestId('row')).toHaveTextContent('{"hidden":true,"next":null}');

    view.unmount();
    render(withSwitch());
    await waitFor(() =>
      expect(screen.getByTestId('row')).toHaveTextContent('{"hidden":true,"next":null}'),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Show again' }));
    await waitFor(() =>
      expect(screen.getByTestId('row')).toHaveTextContent('{"hidden":false,"next":"task"}'),
    );
    expect(localStorage.getItem('agents.gettingStarted.skipped.alice')).toBe('0');
  });

  it('keeps Skip after the first task, and has nothing hidden after the second', async () => {
    localStorage.setItem('agents.gettingStarted.skipped.alice', '1');
    vi.mocked(listAgentConversations).mockResolvedValue(page([conversation('thread_1')]));
    const skipped = () => (
      <FirstRunProvider userId="alice">
        <Switch />
        <Steps />
      </FirstRunProvider>
    );
    const view = render(skipped());
    await waitFor(() =>
      expect(screen.getByTestId('row')).toHaveTextContent('{"hidden":true,"next":null}'),
    );

    view.unmount();
    vi.mocked(listAgentConversations).mockResolvedValue(
      page([conversation('thread_2'), conversation('thread_1')]),
    );
    render(skipped());
    await waitFor(() => expect(screen.getByTestId('steps')).not.toHaveTextContent('null'));
    expect(screen.getByTestId('row')).toHaveTextContent('{"hidden":false,"next":null}');
  });

  it('gives a step the enable key only when it is one Enable away', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue(page([]));
    const steps: unknown[] = [];
    function Probe() {
      steps.push(useFirstRun().step);
      return null;
    }
    const probe = () => (
      <FirstRunProvider userId="alice">
        <Probe />
      </FirstRunProvider>
    );
    // The page's JSON drops a key set to undefined; a strict comparison does not.
    const view = render(probe());
    await waitFor(() => expect(steps.at(-1)).not.toBeNull());
    expect(steps.at(-1)).toStrictEqual({ next: 'task', done: 0, total: 3 });

    view.unmount();
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        model_connections_enabled: true,
        model_connection_required: true,
        disabled_model_connections: 1,
      }),
    );
    render(probe());
    await waitFor(() => expect(steps.at(-1)).not.toBeNull());
    expect(steps.at(-1)).toStrictEqual({ next: 'model', done: 0, total: 4, enable: true });
  });

  it('has no model step for an owner the deployment provides a model to', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue(page([]));
    // No connection of the owner's own: the provided model is what runs.
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        model_connections_enabled: true,
        model_connection_required: false,
        model_connections: [],
        provided_sources: [providedSource(['house-fast'])],
      }),
    );

    render(app());

    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent(
        '"step":{"next":"task","done":0,"total":3}',
      ),
    );
  });

  it('finishes the model step when a connection is saved, without a page change', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue(page([]));
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ model_connections_enabled: true, model_connection_required: true }),
    );
    render(app());
    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent(
        '"step":{"next":"model","done":0,"total":4}',
      ),
    );

    vi.mocked(getAgentConfig).mockResolvedValue(config(offering(['mine'])));
    window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED));

    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent(
        '"step":{"next":"task","done":1,"total":4}',
      ),
    );
    expect(getAgentConfig).toHaveBeenCalledTimes(2);
  });

  describe('for a page that shows every step', () => {
    it('ticks a connected model, GitHub and the first task for an owner with a task', async () => {
      vi.mocked(listAgentConversations).mockResolvedValue(page([conversation('thread_1')]));
      vi.mocked(getAgentConfig).mockResolvedValue(
        config({ ...offering(['mine']), github_connected: true, repos: ['owner/repository'] }),
      );

      render(
        <FirstRunProvider userId="alice">
          <Steps />
        </FirstRunProvider>,
      );

      await waitFor(() =>
        expect(JSON.parse(screen.getByTestId('steps').textContent ?? 'null')).toEqual([
          { id: 'model', done: true },
          { id: 'task', done: true },
          { id: 'connect', done: true },
          { id: 'repository', done: true },
        ]),
      );
    });

    it('reads them for a newcomer who skipped the row, and ticks the model once one is saved', async () => {
      localStorage.setItem('agents.gettingStarted.skipped.alice', '1');
      vi.mocked(listAgentConversations).mockResolvedValue(page([]));
      vi.mocked(getAgentConfig).mockResolvedValue(
        config({ model_connections_enabled: true, model_connection_required: true }),
      );
      render(
        <FirstRunProvider userId="alice">
          <Steps />
          <Reader name="row" />
        </FirstRunProvider>,
      );
      await waitFor(() =>
        expect(screen.getByTestId('steps')).toHaveTextContent(
          '[{"id":"model","done":false},{"id":"task","done":false},{"id":"connect","done":false},{"id":"repository","done":false}]',
        ),
      );
      expect(screen.getByTestId('row')).toHaveTextContent('"step":null');

      vi.mocked(getAgentConfig).mockResolvedValue(config(offering(['mine'])));
      window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED));

      await waitFor(() =>
        expect(screen.getByTestId('steps')).toHaveTextContent('[{"id":"model","done":true}'),
      );
    });

    it('lists only the first task where there is nothing to set up', async () => {
      vi.mocked(listAgentConversations).mockResolvedValue(page([conversation('thread_1')]));
      vi.mocked(getAgentConfig).mockResolvedValue(config({ github_install_url: null }));

      render(
        <FirstRunProvider userId="alice">
          <Steps />
        </FirstRunProvider>,
      );

      await waitFor(() =>
        expect(screen.getByTestId('steps')).toHaveTextContent('[{"id":"task","done":true}]'),
      );
    });

    it('stops asking once no page shows them', async () => {
      vi.mocked(listAgentConversations).mockResolvedValue(
        page([conversation('thread_2'), conversation('thread_1')]),
      );
      const view = render(
        <FirstRunProvider userId="alice">
          <Steps />
        </FirstRunProvider>,
      );
      await waitFor(() => expect(getAgentConfig).toHaveBeenCalledTimes(1));

      view.rerender(<FirstRunProvider userId="alice">{null}</FirstRunProvider>);
      window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED));
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(getAgentConfig).toHaveBeenCalledTimes(1);
    });
  });

  it('tells nothing to anyone while the first answer is out', async () => {
    vi.mocked(listAgentConversations).mockReturnValue(new Promise(() => {}));

    render(app());

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.getByTestId('page')).toHaveTextContent(
      '{"newcomer":false,"asking":true,"onlyThreadId":null,"step":null}',
    );
  });
});

describe('firstRunSteps', () => {
  it('does not ask for repository access that GitHub could not be asked about', () => {
    const steps = firstRunSteps(config({ github_connected: true, repos_incomplete: true }));
    expect(steps.find((step) => step.id === 'repository')?.done).toBe(true);
    const withheld = { github_connected: true, repos_incomplete: true, repos_withheld: true };
    const settled = firstRunSteps(config(withheld));
    expect(settled.find((step) => step.id === 'repository')?.done).toBe(false);
  });

  const ids = (overrides: Partial<AgentConfigApi>) =>
    firstRunSteps(config(overrides)).map(({ id, done }) => `${id}${done ? ' (done)' : ''}`);

  it('lists the first task and GitHub where model connections are not offered', () => {
    expect(ids({})).toEqual(['task', 'connect', 'repository']);
    expect(ids({ model_connections_enabled: false, model_connection_required: true })).toEqual([
      'task',
      'connect',
      'repository',
    ]);
  });

  it('leaves out the GitHub steps nobody can take here', () => {
    const model = { model_connections_enabled: true, model_connection_required: true };
    expect(ids({ ...model, github_install_url: null })).toEqual(['model', 'task']);
    expect(ids({ ...model, github_load_status: 'unavailable' })).toEqual(['model', 'task']);
  });

  it('has the first task alone without a model step or GitHub', () => {
    expect(ids({ github_install_url: null })).toEqual(['task']);
  });

  it('has no model step for an owner with only a provided model, who never connected one', () => {
    const provided = [providedSource(['house-fast'])];
    expect(
      ids({ model_connections_enabled: true, model_connections: [], provided_sources: provided }),
    ).toEqual(['task', 'connect', 'repository']);
  });

  it('asks to enable a disabled connection that could run, rather than to add one', () => {
    const model = { model_connections_enabled: true, model_connection_required: true };
    expect(firstRunSteps(config({ ...model, disabled_model_connections: 1 }))[0]).toEqual({
      id: 'model',
      done: false,
      enable: true,
    });
    expect(firstRunSteps(config({ ...model, disabled_model_connections: 0 }))[0]).toEqual({
      id: 'model',
      done: false,
    });
    expect(
      firstRunSteps(
        config({
          ...offering(['mine']),
          disabled_model_connections: 1,
        }),
      )[0],
    ).toEqual({ id: 'model', done: true });
  });

  it('still asks for a connection where the provided source offers this owner nothing', () => {
    expect(
      ids({
        model_connections_enabled: true,
        model_connection_required: true,
        provided_sources: [providedSource([])],
      }),
    ).toEqual(['model', 'task', 'connect', 'repository']);
  });

  it('counts the owner’s own plan as the model once their newest task ran on it', () => {
    const model = { model_connections_enabled: true, model_connection_required: true };
    expect(ids({ ...model, default_model_connection_id: 'sub_claude-code' })[0]).toBe(
      'model (done)',
    );
    expect(ids({ ...model, default_model_connection_id: 'mconn_test' })[0]).toBe('model');
  });

  it('ticks the first task once the owner has a conversation', () => {
    expect(ids({ github_connected: true, repos: ['owner/repository'] })).toEqual([
      'task',
      'connect (done)',
      'repository (done)',
    ]);
    expect(
      firstRunSteps(config({ github_connected: true, repos: ['owner/repository'] }), true)[0],
    ).toEqual({ id: 'task', done: true });
  });

  it('marks each step behind the owner as done', () => {
    expect(
      ids({
        ...offering(['mine']),
        github_connected: true,
        repos: ['owner/repository'],
      }),
    ).toEqual(['model (done)', 'task', 'connect (done)', 'repository (done)']);
  });
});
