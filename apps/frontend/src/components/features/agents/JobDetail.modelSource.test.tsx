// @vitest-environment jsdom
import { answerQueue, pageConfig } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentConfig, type AgentConfigApi, type AgentJobApi } from '@/lib/api/agents';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { JobDetail } from './JobDetail';
import { announceModelConnectionsChanged } from './composer/modelConnectionEvents';
import type { AgentJob } from './types';
import { undeclaredEfforts } from '@/test/connectionConfig';
import { RUNNING_JOB } from '@/test/agentJobs';
import { soleTurnConversationState } from '@/test/conversationState';

answerQueue('ajob_1', 'succeeded');

const CONNECTION = 'mconn_0123456789abcdef0123456789abcdef';
const OTHER = 'mconn_fedcba9876543210fedcba9876543210';

const CONFIG = pageConfig({
  runtimes: ['codex'],
  model_connections: [
    {
      id: CONNECTION,
      name: 'My provider',
      models: ['shared', 'mine'],
      model_runtimes: { shared: ['codex'], mine: ['codex'] },
      model_efforts: undeclaredEfforts({ shared: ['codex'], mine: ['codex'] }),
    },
    {
      id: OTHER,
      name: 'Other provider',
      models: ['shared'],
      model_runtimes: { shared: ['codex'] },
      model_efforts: undeclaredEfforts({ shared: ['codex'] }),
    },
  ],
});

function makeJob(overrides: Partial<AgentJob> = {}): AgentJob {
  return displayJob({
    runtime: 'codex',
    model: 'shared',
    modelConnectionId: OTHER,
    ...overrides,
  });
}

function laterTurn(overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return {
    ...RUNNING_JOB,
    id: 'ajob_later',
    thread_id: 'ajob_1',
    parent_job_id: 'ajob_1',
    repo: 'owner/repository',
    base_sha: 'abcdef1',
    current_attempt_id: null,
    turn_no: 2,
    state: 'succeeded',
    conversation_state: soleTurnConversationState(overrides.state ?? 'succeeded'),
    task_prompt: 'Later',
    runtime: 'codex',
    model: 'shared',
    ...overrides,
  };
}

async function send(prompt: string) {
  fireEvent.change(screen.getByLabelText('Add a follow-up'), { target: { value: prompt } });
  fireEvent.click(screen.getByRole('button', { name: /^(Send|Queue)$/ }));
}

function sentBody() {
  expect(submitThreadMessage).toHaveBeenCalledTimes(1);
  return vi.mocked(submitThreadMessage).mock.calls[0][1];
}

function chooseModel(name: string) {
  fireEvent.click(screen.getByLabelText('Model for this run'));
  fireEvent.click(screen.getByRole('option', { name }));
}

beforeEach(() => {
  vi.mocked(getAgentConfig).mockReset().mockResolvedValue(CONFIG);
  vi.mocked(submitThreadMessage)
    .mockReset()
    .mockResolvedValue({ pending: null, job: { id: 'ajob_child' } } as never);
});
afterEach(() => cleanup());

describe('follow-up model sources', () => {
  it("switches to another connection's model of the same name", async () => {
    render(<JobDetail job={makeJob({ modelConnectionId: CONNECTION })} />);
    await screen.findByLabelText('Model for this run');
    await waitFor(() => expect(getAgentConfig).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByLabelText('Model for this run')).toHaveAccessibleDescription(
        'shared · My provider',
      ),
    );
    chooseModel('shared · Other provider');
    await send('Use the other key');
    await waitFor(() =>
      expect(sentBody()).toEqual({
        prompt: 'Use the other key',
        model: 'shared',
        model_connection_id: OTHER,
      }),
    );
  });

  it('switches source without carrying an effort the connection does not take', async () => {
    render(<JobDetail job={makeJob({ reasoningEffort: 'high' })} />);
    await waitFor(() => expect(getAgentConfig).toHaveBeenCalled());
    chooseModel('shared · My provider');
    // Shown, not silently changed: the new model offers no `high`.
    expect(
      await screen.findByText('High is not offered for this model; reasoning is back on Auto.'),
    ).toBeVisible();
    await send('Use my key');
    // The parent's level would be inherited; Auto is sent to clear it.
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', {
        prompt: 'Use my key',
        model: 'shared',
        model_connection_id: CONNECTION,
        reasoning_effort: 'auto',
      }),
    );
  });

  it('inherits the source of the newest turn, not of the turn on screen', async () => {
    render(
      <JobDetail
        job={makeJob()}
        threadJobs={[laterTurn({ model: 'mine', model_connection_id: CONNECTION })]}
      />,
    );
    await waitFor(() =>
      expect(screen.getByLabelText('Model for this run')).toHaveAccessibleDescription('mine'),
    );
    // Choosing the viewed turn's pair is a change from the newest one.
    chooseModel('shared · Other provider');
    await send('Back to the other key');
    await waitFor(() =>
      expect(sentBody()).toMatchObject({
        prompt: 'Back to the other key',
        model: 'shared',
        model_connection_id: OTHER,
      }),
    );
  });

  it('holds Send while the inherited source is gone, rather than sending to a namesake', async () => {
    render(
      <JobDetail job={makeJob({ modelConnectionId: 'mconn_ffffffffffffffffffffffffffffffff' })} />,
    );
    expect(
      await screen.findByText(/shared · personal connection \(unavailable\), which is unavailable/),
    ).toBeVisible();
    fireEvent.change(screen.getByLabelText('Add a follow-up'), { target: { value: 'Go on' } });
    expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeDisabled();
    fireEvent.keyDown(screen.getByLabelText('Add a follow-up'), { key: 'Enter' });
    await waitFor(() => expect(screen.getByLabelText('Add a follow-up')).toBeEnabled());
    expect(submitThreadMessage).not.toHaveBeenCalled();
    chooseModel('shared · My provider');
    await send('Go on');
    await waitFor(() =>
      expect(sentBody()).toMatchObject({
        prompt: 'Go on',
        model: 'shared',
        model_connection_id: CONNECTION,
      }),
    );
  });
});

describe('a conversation on a model the deployment provides', () => {
  const PROVIDED = 'oconn_0123456789abcdef0123456789abcdef';

  function providing() {
    vi.mocked(getAgentConfig).mockResolvedValue({
      ...CONFIG,
      provided_sources: [
        {
          id: PROVIDED,
          name: 'House models',
          models: ['shared', 'house-fast'],
          model_runtimes: { shared: ['codex'], 'house-fast': ['codex'] },
          model_efforts: undeclaredEfforts({ shared: ['codex'], 'house-fast': ['codex'] }),
        },
      ],
    });
  }

  it('names the provided source the turn ran on, and inherits it without naming it again', async () => {
    providing();
    render(<JobDetail job={makeJob({ modelConnectionId: PROVIDED })} />);
    await waitFor(() =>
      expect(screen.getByLabelText('Model for this run')).toHaveAccessibleDescription(
        'shared · House models',
      ),
    );
    fireEvent.click(screen.getByLabelText('Model for this run'));
    expect(screen.getByRole('option', { name: 'shared · House models' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(screen.getByRole('option', { name: 'house-fast' })).toBeVisible();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    await send('Go on');
    await waitFor(() => expect(sentBody()).toMatchObject({ prompt: 'Go on' }));
    expect(sentBody()).not.toHaveProperty('model');
    expect(sentBody()).not.toHaveProperty('model_connection_id');
  });

  it('switches a personal conversation onto a provided model by its source id', async () => {
    providing();
    render(<JobDetail job={makeJob()} />);
    await screen.findByLabelText('Model for this run');
    chooseModel('house-fast');
    await send('Use the house model');
    await waitFor(() =>
      expect(sentBody()).toMatchObject({ model: 'house-fast', model_connection_id: PROVIDED }),
    );
  });
});

it('refreshes an explicitly switched personal source and blocks click, Enter and form submission after deletion', async () => {
  render(<JobDetail job={makeJob()} />);
  await screen.findByLabelText('Model for this run');
  chooseModel('shared · My provider');
  fireEvent.change(screen.getByLabelText('Add a follow-up'), {
    target: { value: 'Keep this draft' },
  });
  vi.mocked(getAgentConfig).mockResolvedValue({
    ...CONFIG,
    model_connections: CONFIG.model_connections!.filter((entry) => entry.id !== CONNECTION),
  });
  act(() => announceModelConnectionsChanged());
  await waitFor(() =>
    expect(screen.getByLabelText('Model for this run')).toHaveAccessibleDescription(
      'shared · personal connection (unavailable)',
    ),
  );
  expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: /^(Send|Queue)$/ }));
  fireEvent.keyDown(screen.getByLabelText('Add a follow-up'), { key: 'Enter' });
  fireEvent.submit(screen.getByLabelText('Add a follow-up').closest('form')!);
  await waitFor(() =>
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue('Keep this draft'),
  );
  expect(submitThreadMessage).not.toHaveBeenCalled();
  chooseModel('shared');
  await waitFor(() => expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeEnabled());
  await send('Back to the original');
  await waitFor(() => expect(sentBody()).toEqual({ prompt: 'Back to the original' }));
});

it('gives setup guidance when no connection is left', async () => {
  vi.mocked(getAgentConfig).mockResolvedValue({
    ...CONFIG,
    model_connection_required: true,
    model_connections: [],
  });
  render(<JobDetail job={makeJob({ modelConnectionId: CONNECTION })} />);
  await screen.findByRole('link', { name: 'Set up a model connection' });
  expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeDisabled();
});

describe('follow-up reasoning levels', () => {
  /** Other provider's `shared` declares high and max for Codex. */
  const [mine, other] = CONFIG.model_connections!;
  const declaredOther = {
    ...other,
    model_efforts: {
      shared: { codex: { status: 'supported' as const, levels: ['high', 'max'], reason: '' } },
    },
  };
  const DECLARED: AgentConfigApi = { ...CONFIG, model_connections: [mine, declaredOther] };

  function chooseLevel(name: string) {
    fireEvent.click(screen.getByLabelText('Reasoning for this run'));
    fireEvent.click(screen.getByRole('option', { name }));
  }

  beforeEach(() => {
    vi.mocked(getAgentConfig).mockResolvedValue(DECLARED);
  });

  it('keeps the inherited level and sends nothing for it', async () => {
    render(<JobDetail job={makeJob({ reasoningEffort: 'max' })} />);
    await waitFor(() =>
      expect(screen.getByLabelText('Reasoning for this run')).toHaveAccessibleDescription('Max'),
    );
    await send('Again');
    await waitFor(() => expect(sentBody()).toEqual({ prompt: 'Again' }));
  });

  it('sends a changed level, and "auto" to go back to the provider default', async () => {
    render(<JobDetail job={makeJob({ reasoningEffort: 'max' })} />);
    await waitFor(() =>
      expect(screen.getByLabelText('Reasoning for this run')).toHaveAccessibleDescription('Max'),
    );
    chooseLevel('Auto');
    await send('Default please');
    await waitFor(() =>
      expect(sentBody()).toEqual({ prompt: 'Default please', reasoning_effort: 'auto' }),
    );
  });
});
