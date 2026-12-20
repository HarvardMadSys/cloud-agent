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

import { agentConfig, providedSource } from '@/test/connectionConfig';

import { MODEL_CONNECTIONS_CHANGED } from './composer/modelConnectionEvents';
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
    // Unless a test offers them, this deployment offers no model connections.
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

// What each reader of the answer sees, laid out so a test can compare them.
function Reader({ name }: { name: string }) {
  const { newcomer, onlyThreadId, step } = useFirstRun();
  return <p data-testid={name}>{JSON.stringify({ newcomer, onlyThreadId, step })}</p>;
}

function app() {
  return (
    <FirstRunProvider userId="alice">
      <Reader name="sidebar" />
      <Reader name="page" />
    </FirstRunProvider>
  );
}

// The sidebar's Skip and the Settings row that undoes it.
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
    // The step waits on a second answer, `/config`, asked only of a newcomer.
    await waitFor(() =>
      expect(screen.getByTestId('sidebar')).toHaveTextContent('"next":"connect","done":0'),
    );
    expect(screen.getByTestId('sidebar')).toHaveTextContent('"newcomer":true');
    // Every reader gets the same answer.
    expect(screen.getByTestId('page')).toHaveTextContent(
      screen.getByTestId('sidebar').textContent ?? '',
    );
    // Archived conversations count: putting one away does not make its owner new.
    expect(listAgentConversations).toHaveBeenCalledTimes(1);
    expect(listAgentConversations).toHaveBeenCalledWith({ includeArchived: true, limit: 2 });

    // The first task is created on the new-task page and explained on its own.
    nav.pathname = '/job-thread_1';
    view.rerender(app());
    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent('"onlyThreadId":"thread_1"'),
    );
    expect(screen.getByTestId('sidebar')).toHaveTextContent('"step":null');

    nav.pathname = '/';
    view.rerender(app());
    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent('"onlyThreadId":null'),
    );
    expect(listAgentConversations).toHaveBeenCalledTimes(3);

    // Two settle it: nothing anyone is told depends on the answer any more.
    nav.pathname = '/job-thread_2';
    view.rerender(app());
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(listAgentConversations).toHaveBeenCalledTimes(3);
  });

  it('asks nothing more of an owner who has a conversation', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue(page([conversation('thread_1')]));

    render(app());

    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent('"onlyThreadId":"thread_1"'),
    );
    expect(screen.getByTestId('page')).toHaveTextContent('"newcomer":false');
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
      expect(screen.getByTestId('row')).toHaveTextContent('{"hidden":false,"next":"connect"}'),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Skip' }));
    expect(screen.getByTestId('row')).toHaveTextContent('{"hidden":true,"next":null}');

    // Another visit in this browser: still put away, and Settings can say so.
    view.unmount();
    render(withSwitch());
    await waitFor(() =>
      expect(screen.getByTestId('row')).toHaveTextContent('{"hidden":true,"next":null}'),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Show again' }));
    await waitFor(() =>
      expect(screen.getByTestId('row')).toHaveTextContent('{"hidden":false,"next":"connect"}'),
    );
    expect(localStorage.getItem('agents.gettingStarted.skipped.alice')).toBeNull();
  });

  it('has nothing hidden from someone who is no longer new', async () => {
    localStorage.setItem('agents.gettingStarted.skipped.alice', '1');
    vi.mocked(listAgentConversations).mockResolvedValue(page([conversation('thread_1')]));

    render(withSwitch());

    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent('"onlyThreadId":"thread_1"'),
    );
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
    expect(steps.at(-1)).toStrictEqual({ next: 'connect', done: 0, total: 3 });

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

  it('counts a model the deployment provides as the model connection', async () => {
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
        '"step":{"next":"connect","done":1,"total":4}',
      ),
    );
  });

  it('finishes the model step when a connection is saved, without a page change', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue(page([]));
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ model_connections_enabled: true, model_connection_required: true }),
    );
    render(app());
    // The model connection comes first: nothing runs without one.
    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent(
        '"step":{"next":"model","done":0,"total":4}',
      ),
    );

    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ model_connections_enabled: true, model_connection_required: false }),
    );
    window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED));

    await waitFor(() =>
      expect(screen.getByTestId('page')).toHaveTextContent(
        '"step":{"next":"connect","done":1,"total":4}',
      ),
    );
    expect(getAgentConfig).toHaveBeenCalledTimes(2);
  });

  // The Getting started settings page reads every step, ticked, whoever opens
  // it. It showed none ticked, so a connected model read as one still to add.
  describe('for a page that shows every step', () => {
    function Steps() {
      const steps = useFirstRunSteps();
      return <p data-testid="steps">{JSON.stringify(steps)}</p>;
    }

    it('ticks a connected model, GitHub and the first task for an owner with a task', async () => {
      vi.mocked(listAgentConversations).mockResolvedValue(page([conversation('thread_1')]));
      vi.mocked(getAgentConfig).mockResolvedValue(
        config({
          model_connections_enabled: true,
          model_connection_required: false,
          github_connected: true,
          repos: ['owner/repository'],
        }),
      );

      render(
        <FirstRunProvider userId="alice">
          <Steps />
        </FirstRunProvider>,
      );

      await waitFor(() =>
        expect(JSON.parse(screen.getByTestId('steps').textContent ?? 'null')).toEqual([
          { id: 'model', done: true },
          { id: 'connect', done: true },
          { id: 'repository', done: true },
          { id: 'task', done: true },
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
          '[{"id":"model","done":false},{"id":"connect","done":false},{"id":"repository","done":false},{"id":"task","done":false}]',
        ),
      );
      // Skipped: the row still shows nothing.
      expect(screen.getByTestId('row')).toHaveTextContent('"step":null');

      vi.mocked(getAgentConfig).mockResolvedValue(
        config({ model_connections_enabled: true, model_connection_required: false }),
      );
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
      vi.mocked(listAgentConversations).mockResolvedValue(page([conversation('thread_1')]));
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
      '{"newcomer":false,"onlyThreadId":null,"step":null}',
    );
  });
});

describe('firstRunSteps', () => {
  const ids = (overrides: Partial<AgentConfigApi>) =>
    firstRunSteps(config(overrides)).map(({ id, done }) => `${id}${done ? ' (done)' : ''}`);

  it('lists GitHub and the first task where model connections are not offered', () => {
    expect(ids({})).toEqual(['connect', 'repository', 'task']);
    expect(ids({ model_connections_enabled: false, model_connection_required: true })).toEqual([
      'connect',
      'repository',
      'task',
    ]);
  });

  it('leaves out the GitHub steps nobody can take here', () => {
    const model = { model_connections_enabled: true, model_connection_required: true };
    expect(ids({ ...model, github_install_url: null })).toEqual(['model', 'task']);
    expect(ids({ ...model, github_load_status: 'unavailable' })).toEqual(['model', 'task']);
  });

  it('has nothing to set up without a model step or GitHub', () => {
    expect(ids({ github_install_url: null })).toEqual([]);
  });

  it('puts the model step behind an owner with only a provided model', () => {
    const provided = [providedSource(['house-fast'])];
    expect(
      ids({ model_connections_enabled: true, model_connections: [], provided_sources: provided }),
    ).toEqual(['model (done)', 'connect', 'repository', 'task']);
    // A provided model that can run is enough, whatever else an answer says.
    expect(
      ids({
        model_connections_enabled: true,
        model_connection_required: true,
        provided_sources: provided,
      }),
    ).toEqual(['model (done)', 'connect', 'repository', 'task']);
  });

  it('asks to enable a disabled connection that could run, rather than to add one', () => {
    const model = { model_connections_enabled: true, model_connection_required: true };
    expect(firstRunSteps(config({ ...model, disabled_model_connections: 1 }))[0]).toEqual({
      id: 'model',
      done: false,
      enable: true,
    });
    // None of theirs could run once enabled: a connection is still to be added.
    expect(firstRunSteps(config({ ...model, disabled_model_connections: 0 }))[0]).toEqual({
      id: 'model',
      done: false,
    });
    // Something runs already: the step is behind them, whatever else is disabled.
    expect(
      firstRunSteps(
        config({
          model_connections_enabled: true,
          model_connection_required: false,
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
    ).toEqual(['model', 'connect', 'repository', 'task']);
  });

  it('counts the owner’s own plan as the model once their newest task ran on it', () => {
    const model = { model_connections_enabled: true, model_connection_required: true };
    expect(ids({ ...model, default_model_connection_id: 'sub_claude-code' })[0]).toBe(
      'model (done)',
    );
    // A connection's id says nothing of the kind: the server's answer stands.
    expect(ids({ ...model, default_model_connection_id: 'mconn_test' })[0]).toBe('model');
  });

  it('ticks the first task once the owner has a conversation', () => {
    expect(ids({ github_connected: true, repos: ['owner/repository'] })).toEqual([
      'connect (done)',
      'repository (done)',
      'task',
    ]);
    expect(
      firstRunSteps(config({ github_connected: true, repos: ['owner/repository'] }), true).at(-1),
    ).toEqual({ id: 'task', done: true });
  });

  it('marks each step behind the owner as done', () => {
    expect(
      ids({
        model_connections_enabled: true,
        model_connection_required: false,
        github_connected: true,
        repos: ['owner/repository'],
      }),
    ).toEqual(['model (done)', 'connect (done)', 'repository (done)', 'task']);
  });
});
