import { describe, expect, it } from 'vitest';
import type { AgentConfigApi } from '@/lib/api/agents';
import {
  agentConfig,
  providedSource,
  TEST_PROVIDED,
  undeclaredEfforts,
} from '@/test/connectionConfig';
import {
  chatSignIn,
  chatSubscription,
  composerMode,
  findSource,
  hasRunnableProvidedModel,
  isProvidedId,
  isSubscriptionId,
  keepsSignIn,
  leadingProvidedSource,
  modelSetupRequired,
  agentMode,
  composerAgents,
  modelsModeName,
  modeRuntimes,
  runtimeSubscription,
  providedSources,
  sourceMode,
  subscriptionSources,
  usageSourceKey,
} from './providedModels';

function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: [],
    runtimes: ['codex'],
    github_connected: true,
    github_install_url: null,
    model_connections_enabled: true,
    ...overrides,
  });
}

describe('provided sources in the configuration', () => {
  const source = providedSource(['house-fast']);

  it('are found by id beside the owner’s own connections', () => {
    const loaded = config({
      provided_sources: [source],
      model_connections: [
        {
          id: 'mconn_test',
          name: 'Mine',
          models: [],
          model_runtimes: {},
          model_efforts: undeclaredEfforts({}),
        },
      ],
    });
    expect(findSource(loaded, TEST_PROVIDED)?.name).toBe('House models');
    expect(findSource(loaded, 'mconn_test')?.name).toBe('Mine');
    expect(findSource(loaded, 'oconn_ffffffffffffffffffffffffffffffff')).toBeUndefined();
    expect(findSource(loaded, null)).toBeUndefined();
    expect(isProvidedId(TEST_PROVIDED)).toBe(true);
    expect(isProvidedId('mconn_test')).toBe(false);
    expect(isProvidedId(null)).toBe(false);
  });

  it('are not offered where model connections are switched off, or before /config answers', () => {
    expect(providedSources(config({ provided_sources: [source] }))).toEqual([source]);
    expect(
      providedSources(config({ provided_sources: [source], model_connections_enabled: false })),
    ).toEqual([]);
    expect(providedSources(config())).toEqual([]);
    expect(providedSources(null)).toEqual([]);
  });

  it('lead with the first, the oldest, where new owners start', () => {
    const other = { ...source, id: 'oconn_ffffffffffffffffffffffffffffffff' };
    expect(leadingProvidedSource(config({ provided_sources: [other, source] }))).toBe(other);
    expect(leadingProvidedSource(config({ provided_sources: [source, other] }))).toBe(source);
    expect(leadingProvidedSource(config())).toBeUndefined();
  });
});

describe('what the composer’s models mode runs on, by name', () => {
  const house = providedSource(['house-fast']);
  const signIn = { name: 'Example Models', base_url: 'https://models.example/v1' };
  function mine(name: string, id = 'mconn_test') {
    return { id, name, models: [], model_runtimes: {}, model_efforts: undeclaredEfforts({}) };
  }

  it('is the one name the owner’s connections and the provided sources go by', () => {
    expect(modelsModeName(config({ model_connections: [mine('Example Models')] }))).toBe(
      'Example Models',
    );
    expect(modelsModeName(config({ provided_sources: [house] }))).toBe('House models');
    // Two connections to one provider, or one beside a provided source of that name: one name.
    const twice = [mine('Example Models', 'mconn_a'), mine(' Example Models ', 'mconn_b')];
    expect(modelsModeName(config({ model_connections: twice }))).toBe('Example Models');
    expect(
      modelsModeName(
        config({ model_connections: [mine('House models')], provided_sources: [house] }),
      ),
    ).toBe('House models');
  });

  it('is none where they go by several names: the copy then says a model connection', () => {
    const two = [mine('Example Models', 'mconn_a'), mine('Mine', 'mconn_b')];
    expect(modelsModeName(config({ model_connections: two, model_sign_in: signIn }))).toBeNull();
    expect(
      modelsModeName(config({ model_connections: [mine('Mine')], provided_sources: [house] })),
    ).toBeNull();
  });

  it('is the provider the deployment offers a key at, while the owner has nothing to run on', () => {
    expect(modelsModeName(config({ model_sign_in: signIn }))).toBe('Example Models');
    expect(modelsModeName(config({ model_sign_in: { ...signIn, creates_account: true } }))).toBe(
      'Example Models',
    );
    // A disabled connection is asked to be enabled instead of a key fetched.
    expect(
      modelsModeName(config({ model_sign_in: signIn, disabled_model_connections: 1 })),
    ).toBeNull();
  });

  it('names nothing where model connections are switched off, or before /config answers', () => {
    const off = { model_connections_enabled: false };
    expect(modelsModeName(config({ ...off, model_connections: [mine('Mine')] }))).toBeNull();
    expect(modelsModeName(config({ ...off, provided_sources: [house] }))).toBeNull();
    expect(modelsModeName(config({ ...off, model_sign_in: signIn }))).toBeNull();
    expect(modelsModeName(config())).toBeNull();
    expect(modelsModeName(null)).toBeNull();
  });
});

describe('whether the owner must add a connection of their own', () => {
  const runnable = providedSource(['house-fast']);

  it('follows the server', () => {
    expect(modelSetupRequired(config({ model_connection_required: true }))).toBe(true);
    expect(modelSetupRequired(config({ model_connection_required: false }))).toBe(false);
    expect(modelSetupRequired(config())).toBe(false);
    expect(modelSetupRequired(null)).toBe(false);
  });

  it('is never asked of an owner a provided model can run for', () => {
    const loaded = config({ model_connection_required: true, provided_sources: [runnable] });
    expect(hasRunnableProvidedModel(loaded)).toBe(true);
    expect(modelSetupRequired(loaded)).toBe(false);
  });

  it('is still asked where the provided source offers this owner nothing that runs', () => {
    // Every model withheld from this account: the source is listed with none.
    const withheld = providedSource([]);
    // Listed, but no agent can run it yet.
    const unverified = providedSource(['house-fast'], {}, []);
    for (const source of [withheld, unverified]) {
      const loaded = config({ model_connection_required: true, provided_sources: [source] });
      expect(hasRunnableProvidedModel(loaded)).toBe(false);
      expect(modelSetupRequired(loaded)).toBe(true);
    }
  });
});

describe('the line that says a turn ran on a provided model', () => {
  it('names this deployment for a provided turn, and is absent otherwise', () => {
    expect(usageSourceKey({ source: 'provided' })).toBe('modelSource.usageProvided');
    expect(usageSourceKey({ source: 'personal' })).toBeNull();
    // A turn that named no connection has no source.
    expect(usageSourceKey({ source: null })).toBeNull();
    expect(usageSourceKey(null)).toBeNull();
  });
});

describe('agents on the owner’s own subscriptions', () => {
  const claude = {
    id: 'sub_claude-code',
    name: 'Claude',
    agent: 'Claude Code',
    models: ['opus', 'sonnet'],
    model_runtimes: { opus: ['claude-code'], sonnet: ['claude-code'] },
    model_efforts: {},
  };

  it('are told apart from connections by their id', () => {
    expect(isSubscriptionId('sub_claude-code')).toBe(true);
    expect(isSubscriptionId(TEST_PROVIDED)).toBe(false);
    expect(isSubscriptionId('mconn_test')).toBe(false);
    expect(isSubscriptionId(undefined)).toBe(false);
  });

  it('are offered only where model connections are on', () => {
    expect(subscriptionSources(config({ subscription_sources: [claude] }))).toEqual([claude]);
    expect(
      subscriptionSources(
        config({ subscription_sources: [claude], model_connections_enabled: false }),
      ),
    ).toEqual([]);
    expect(subscriptionSources(config())).toEqual([]);
  });

  it('name the sign-in of a chat on that agent only', () => {
    const loaded = config({ subscription_sources: [claude] });
    expect(findSource(loaded, 'sub_claude-code')?.name).toBe('Claude');
    expect(chatSubscription(loaded, 'sub_claude-code', 'claude-code')?.agent).toBe('Claude Code');
    expect(chatSubscription(loaded, 'sub_claude-code', 'codex')).toBeUndefined();
    expect(chatSubscription(loaded, 'sub_codex', 'codex')).toBeUndefined();
    expect(chatSubscription(loaded, TEST_PROVIDED, 'claude-code')).toBeUndefined();
    expect(chatSubscription(loaded, 'sub_claude-code', undefined)).toBeUndefined();
  });

  it('say whose sign-in the deployment keeps for the owner’s other chats', () => {
    const keeping = config({ kept_sign_in_runtimes: ['codex', 'grok'] });
    expect(keepsSignIn(keeping, 'codex')).toBe(true);
    expect(keepsSignIn(keeping, 'claude-code')).toBe(false);
    expect(keepsSignIn(config(), 'codex')).toBe(false);
    expect(keepsSignIn(null, 'codex')).toBe(false);
  });

  it('name what a chat on one signs in to, and whether that sign-in is kept', () => {
    const loaded = config({ subscription_sources: [claude] });
    expect(chatSignIn(loaded, 'sub_claude-code', 'claude-code')).toEqual({
      account: 'Claude',
      agent: 'Claude Code',
      runtime: 'claude-code',
      kept: false,
    });
    const keeping = config({
      subscription_sources: [claude],
      kept_sign_in_runtimes: ['claude-code'],
    });
    expect(chatSignIn(keeping, 'sub_claude-code', 'claude-code')?.kept).toBe(true);
    expect(chatSignIn(loaded, TEST_PROVIDED, 'claude-code')).toBeUndefined();
    expect(chatSignIn(null, 'sub_claude-code', 'claude-code')).toBeUndefined();
  });
});

describe('the new-task composer’s own-subscription mode', () => {
  const claude = {
    id: 'sub_claude-code',
    name: 'Claude',
    agent: 'Claude Code',
    models: ['opus'],
    model_runtimes: { opus: ['claude-code'] },
    model_efforts: {},
  };
  const grok = {
    id: 'sub_grok',
    name: 'Grok',
    agent: 'Grok Build',
    models: ['grok-4.7'],
    model_runtimes: { 'grok-4.7': ['grok'] },
    model_efforts: {},
  };
  const both = config({
    runtimes: ['claude-code', 'codex', 'grok'],
    sign_in_only_runtimes: ['grok'],
    subscription_sources: [grok, claude],
  });

  it('is where a choice’s source belongs', () => {
    expect(sourceMode('sub_grok')).toBe('subscription');
    expect(sourceMode(TEST_PROVIDED)).toBe('models');
    expect(sourceMode('mconn_test')).toBe('models');
    expect(sourceMode(null)).toBe('models');
  });

  it('lists only its own agents, in the deployment’s order', () => {
    // A connection runs none of the sign-in-only agents.
    expect(modeRuntimes(both, 'models')).toEqual(['claude-code', 'codex']);
    expect(modeRuntimes(both, 'subscription')).toEqual(['claude-code', 'grok']);
    // Where no agent runs only on a subscription, nothing is hidden.
    expect(modeRuntimes(config({ runtimes: ['codex'] }), 'models')).toEqual(['codex']);
    expect(modeRuntimes(config({ runtimes: ['codex'] }), 'subscription')).toEqual([]);
    expect(modeRuntimes(null, 'models')).toEqual([]);
  });

  it('opens where the owner chose, else where their default model runs', () => {
    expect(composerMode(both, null)).toBe('models');
    expect(composerMode(both, 'subscription')).toBe('subscription');
    const onPlan = {
      ...both,
      default_model: 'opus',
      default_model_connection_id: 'sub_claude-code',
    };
    expect(composerMode(onPlan, null)).toBe('subscription');
    expect(composerMode(onPlan, 'models')).toBe('models');
  });

  it('lists every agent either mode runs in one menu, and puts each where it runs', () => {
    expect(composerAgents(both)).toEqual(['claude-code', 'codex', 'grok']);
    expect(composerAgents(config({ runtimes: ['codex'] }))).toEqual(['codex']);
    expect(composerAgents(null)).toEqual([]);
    // An agent both run stays in the mode it is in.
    expect(agentMode(both, 'models', 'claude-code')).toBe('models');
    expect(agentMode(both, 'subscription', 'claude-code')).toBe('subscription');
    // One only a plan runs is on the plan, and one no plan runs is not.
    expect(agentMode(both, 'models', 'grok')).toBe('subscription');
    expect(agentMode(both, 'subscription', 'codex')).toBe('models');
    // Before /config answers, nothing moves.
    expect(agentMode(null, 'models', 'grok')).toBe('models');
  });

  it('finds the plan that runs an agent, while the deployment offers one', () => {
    expect(runtimeSubscription(both, 'grok')?.name).toBe('Grok');
    expect(runtimeSubscription(both, 'claude-code')?.name).toBe('Claude');
    expect(runtimeSubscription(both, 'codex')).toBeUndefined();
    expect(runtimeSubscription({ ...both, model_connections_enabled: false }, 'grok')).toBe(
      undefined,
    );
  });

  it('is never the subscription one once no agent runs on a plan', () => {
    const none = config({ runtimes: ['claude-code', 'codex'] });
    expect(composerMode(none, 'subscription')).toBe('models');
    const off = { ...both, model_connections_enabled: false };
    expect(composerMode(off, 'subscription')).toBe('models');
    // Before /config answers, a kept choice stands.
    expect(composerMode(null, 'subscription')).toBe('subscription');
  });
});
