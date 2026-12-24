import { describe, expect, it } from 'vitest';
import type { AgentConfigApi } from '@/lib/api/agents';
import { translate } from '@/lib/i18n/translate';
import {
  choiceKey,
  choiceLabel,
  isModelUnavailable,
  listedChoices,
  modelOverride,
  modelPicker,
  NO_MODEL,
  resolvedChoice,
  storedChoice,
  turnChoice,
  turnModelPicker,
} from './modelSource';
import { agentConfig, undeclaredEfforts } from '@/test/connectionConfig';

const A = 'mconn_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
const B = 'mconn_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';
const t = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate('en', key, vars);

const config = agentConfig({
  repos: [],
  runtimes: ['claude-code', 'codex', 'opencode'],
  model_connections: [
    {
      id: A,
      name: 'Alpha',
      models: ['gpt-5'],
      model_runtimes: { 'gpt-5': ['codex', 'opencode'] },
      model_efforts: undeclaredEfforts({ 'gpt-5': ['codex', 'opencode'] }),
    },
    {
      id: B,
      name: 'Beta',
      models: ['gpt-5'],
      model_runtimes: { 'gpt-5': ['opencode'] },
      model_efforts: undeclaredEfforts({ 'gpt-5': ['opencode'] }),
    },
  ],
  github_connected: true,
  github_install_url: null,
});

describe('model choices', () => {
  it('gives every source of one model name its own identity', () => {
    const keys = listedChoices(config, 'opencode').map(choiceKey);
    expect(new Set(keys).size).toBe(keys.length);
    expect(keys).toEqual([`["${A}","gpt-5"]`, `["${B}","gpt-5"]`]);
    // A name that looks like a key cannot pass for one.
    expect(choiceKey({ model: '[odd]', connectionId: null })).toBe('[null,"[odd]"]');
  });

  it('keys and labels a model by its name alone where only one source offers it', () => {
    const picker = modelPicker(
      config,
      listedChoices(config, 'codex'),
      {
        model: 'gpt-5',
        connectionId: A,
      },
      () => {},
      t,
    );
    expect(picker.options).toEqual(['gpt-5']);
    expect(picker.value).toBe('gpt-5');
    // Two connections list it, so the label still says which one this is.
    expect(picker.optionLabels['gpt-5']).toBe('gpt-5 · Alpha');
  });

  it('reads a stored model as a model with no source, never as an encoded key', () => {
    expect(storedChoice(`["${A}","gpt-5"]`, undefined)).toEqual({
      model: `["${A}","gpt-5"]`,
      connectionId: null,
    });
    expect(storedChoice('gpt-5', '')).toEqual({ model: 'gpt-5', connectionId: null });
    expect(storedChoice('', A)).toEqual({ model: '', connectionId: null });
  });

  it('labels and keeps an unavailable personal choice instead of swapping it', () => {
    const gone = { model: 'gpt-5', connectionId: 'mconn_cccccccccccccccccccccccccccccccc' };
    const picker = modelPicker(config, listedChoices(config, 'codex'), gone, () => {}, t);
    expect(picker.value).toBe(choiceKey(gone));
    expect(picker.options[0]).toBe(picker.value);
    expect(picker.optionLabels[picker.value]).toBe('gpt-5 · personal connection (unavailable)');
    expect(picker.optionLabels[choiceKey({ model: 'gpt-5', connectionId: A })]).toBe(
      'gpt-5 · Alpha',
    );
    expect(picker.options).toHaveLength(2);
  });

  it('offers nothing to pick when nothing can run, so the inherited model is named', () => {
    const empty = { ...config, model_connections: [] };
    const inherited = { model: 'gpt-5', connectionId: A };
    expect(turnModelPicker(empty, 'codex', inherited, () => {}, t, inherited)).toBeNull();
  });
});

describe('modelOverride', () => {
  const parent = { model: 'gpt-5', modelConnectionId: A };

  it('sends nothing for the inherited pair', () => {
    expect(modelOverride(parent, { model: 'gpt-5', connectionId: A })).toEqual({});
  });

  it('sends the model again when only the source changes', () => {
    expect(modelOverride(parent, { model: 'gpt-5', connectionId: B })).toEqual({
      model: 'gpt-5',
      model_connection_id: B,
    });
    expect(modelOverride(parent, { model: 'gpt-5', connectionId: null })).toEqual({
      model: 'gpt-5',
    });
    expect(
      modelOverride(
        { model: 'gpt-5', modelConnectionId: null },
        { model: 'gpt-5', connectionId: A },
      ),
    ).toEqual({ model: 'gpt-5', model_connection_id: A });
  });
});

describe('per-model availability', () => {
  const mixed = {
    ...config,
    model_connections: [
      {
        id: A,
        name: 'Mixed',
        models: ['verified', 'fresh'],
        // `fresh` was added after verification: it is listed, but not usable yet.
        model_runtimes: { verified: ['claude-code', 'codex', 'kilo', 'opencode', 'pi'] },
        model_efforts: undeclaredEfforts({
          verified: ['claude-code', 'codex', 'kilo', 'opencode', 'pi'],
        }),
      },
    ],
  } as AgentConfigApi;

  it('offers only the models verified for the agent, never the whole connection', () => {
    for (const runtime of ['codex', 'claude-code', 'pi']) {
      expect(listedChoices(mixed, runtime)).toEqual([{ model: 'verified', connectionId: A }]);
    }
    expect(listedChoices(mixed, 'goose')).toEqual([]);
    // Beta's `gpt-5` is verified for opencode only, so codex is offered Alpha's alone.
    expect(listedChoices(config, 'codex').map((choice) => choice.connectionId)).toEqual([A]);
    expect(listedChoices(config, 'claude-code')).toEqual([]);
  });

  it('never names the API an agent reaches a model on', () => {
    const choice = { model: 'verified', connectionId: A };
    expect(choiceLabel(mixed, choice, t)).toBe('verified');
    expect(
      choiceLabel(mixed, { model: 'fresh', connectionId: A }, t, {
        unavailable: true,
      }),
    ).toBe('fresh (unavailable)');
  });
});

describe('models the deployment provides', () => {
  const P = 'oconn_dddddddddddddddddddddddddddddddd';
  const S = 'oconn_ffffffffffffffffffffffffffffffff';
  /** The oldest provided source, with three models. */
  const house = {
    id: P,
    name: 'House models',
    models: ['gpt-5', 'house-fast', 'house-open'],
    model_runtimes: {
      'gpt-5': ['codex', 'opencode'],
      'house-fast': ['codex'],
      'house-open': ['codex'],
    },
    model_efforts: undeclaredEfforts({
      'gpt-5': ['codex', 'opencode'],
      'house-fast': ['codex'],
      'house-open': ['codex'],
    }),
    model_prices: {},
    model_context_lengths: {},
    model_notes: {},
  };
  /** A second provided source, with two models. */
  const spentHouse = {
    id: S,
    name: 'Spent house',
    models: ['house-spent', 'house-idle'],
    model_runtimes: { 'house-spent': ['codex'], 'house-idle': ['codex'] },
    model_efforts: undeclaredEfforts({ 'house-spent': ['codex'], 'house-idle': ['codex'] }),
    model_prices: {},
    model_context_lengths: {},
    model_notes: {},
  };
  const provided = {
    ...config,
    model_connections_enabled: true,
    provided_sources: [house, spentHouse],
  } as AgentConfigApi;
  const pick = (model: string, connectionId = P) => ({ model, connectionId });
  const codex = (loaded: AgentConfigApi = provided) =>
    modelPicker(loaded, listedChoices(loaded, 'codex'), NO_MODEL, () => {}, t);

  it('lists provided models first, each with its source id, filtered by the agent', () => {
    expect(listedChoices(provided, 'codex')).toEqual([
      pick('gpt-5'),
      pick('house-fast'),
      pick('house-open'),
      pick('house-spent', S),
      pick('house-idle', S),
      pick('gpt-5', A),
    ]);
    // Only what each agent can run, exactly as for the owner's own connections.
    expect(listedChoices(provided, 'opencode')).toEqual([
      pick('gpt-5'),
      pick('gpt-5', A),
      pick('gpt-5', B),
    ]);
    expect(listedChoices(provided, 'claude-code')).toEqual([]);
  });

  it('lists each source’s models under its heading, naming the source in a label only where two list a model', () => {
    const picker = codex();
    // Who runs a model, by its source's name: what the deployment includes,
    // then the owner's own connections.
    expect(picker.optionGroups).toEqual({
      [choiceKey(pick('gpt-5'))]: 'Included · House models',
      'house-fast': 'Included · House models',
      'house-open': 'Included · House models',
      'house-spent': 'Included · Spent house',
      'house-idle': 'Included · Spent house',
      [choiceKey(pick('gpt-5', A))]: 'Your connection · Alpha',
    });
    expect(picker.options).toEqual([
      choiceKey(pick('gpt-5')),
      'house-fast',
      'house-open',
      'house-spent',
      'house-idle',
      choiceKey(pick('gpt-5', A)),
    ]);
    expect(picker.optionLabels[choiceKey(pick('gpt-5'))]).toBe('gpt-5 · House models');
    expect(picker.optionLabels[choiceKey(pick('gpt-5', A))]).toBe('gpt-5 · Alpha');
    expect(picker.optionLabels['house-fast']).toBe('house-fast');
  });

  it('offers every model of every provided source, with nothing to count down', () => {
    const chosen: unknown[] = [];
    const picker = modelPicker(
      provided,
      listedChoices(provided, 'codex'),
      NO_MODEL,
      (choice) => chosen.push(choice),
      t,
    );
    expect(picker).not.toHaveProperty('optionNotes');
    expect(picker).not.toHaveProperty('disabledOptions');
    expect(picker.optionLabels['house-spent']).toBe('house-spent');
    picker.onChange('house-spent');
    expect(chosen).toEqual([pick('house-spent', S)]);
    expect(listedChoices(provided, 'codex')).toContainEqual(pick('house-spent', S));
    expect(isModelUnavailable(provided, 'codex', pick('house-spent', S))).toBe(false);
  });

  it('finds the source name of a turn that ran on a provided connection', () => {
    // A turn's `modelConnectionId` is the source id: `oconn_…` resolves like `mconn_…`.
    expect(choiceLabel(provided, turnChoice({ model: 'gpt-5', modelConnectionId: P }), t)).toBe(
      'gpt-5 · House models',
    );
    expect(
      choiceLabel(provided, turnChoice({ model: 'house-fast', modelConnectionId: P }), t),
    ).toBe('house-fast');
    // A provided source that is gone is never called a personal connection.
    const gone = pick('gpt-5', 'oconn_eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee');
    expect(choiceLabel(provided, gone, t, { unavailable: true })).toBe(
      'gpt-5 · provided by this deployment (unavailable)',
    );
  });

  it('resolves a default that names a provided source', () => {
    expect(
      resolvedChoice({
        ...provided,
        default_model: 'house-fast',
        default_model_connection_id: P,
      }),
    ).toEqual(pick('house-fast'));
  });

  it('offers nothing where model connections are switched off', () => {
    const off = { ...provided, model_connections_enabled: false } as AgentConfigApi;
    expect(listedChoices(off, 'codex')).toEqual([]);
    expect(listedChoices(off, 'codex')).toEqual([]);
  });
});

describe('agents on the owner’s own subscriptions', () => {
  const SUB = 'sub_claude-code';
  const subscribed = {
    ...config,
    model_connections_enabled: true,
    subscription_sources: [
      {
        id: SUB,
        name: 'Claude',
        agent: 'Claude Code',
        models: ['opus', 'sonnet'],
        model_runtimes: { opus: ['claude-code'], sonnet: ['claude-code'] },
        model_efforts: {},
      },
    ],
  } as AgentConfigApi;

  it('always says a model runs on the owner’s own plan', () => {
    const picker = modelPicker(
      subscribed,
      listedChoices(subscribed, 'claude-code'),
      NO_MODEL,
      () => {},
      t,
    );
    expect(picker.optionLabels.opus).toBe('opus · your Claude plan');
    expect(choiceLabel(config, { model: 'opus', connectionId: SUB }, t)).toBe(
      'opus · your own subscription',
    );
  });

  // A connection of the owner's own also runs Claude Code.
  const C = 'mconn_cccccccccccccccccccccccccccccccc';
  const mixed = {
    ...subscribed,
    model_connections: [
      ...config.model_connections,
      {
        id: C,
        name: 'Gamma',
        models: ['sonnet'],
        model_runtimes: { sonnet: ['claude-code'] },
        model_efforts: undeclaredEfforts({ sonnet: ['claude-code'] }),
      },
    ],
  } as AgentConfigApi;

  it('keeps each composer mode to its own kind of source', () => {
    expect(listedChoices(mixed, 'claude-code', 'models')).toEqual([
      { model: 'sonnet', connectionId: C },
    ]);
    expect(listedChoices(mixed, 'claude-code', 'subscription')).toEqual([
      { model: 'opus', connectionId: SUB },
      { model: 'sonnet', connectionId: SUB },
    ]);
    // With no mode, every kind, the subscription's after the connections: what a
    // kept pick is checked against. Its models are listed for its own agent only.
    expect(listedChoices(mixed, 'claude-code')).toEqual([
      { model: 'sonnet', connectionId: C },
      { model: 'opus', connectionId: SUB },
      { model: 'sonnet', connectionId: SUB },
    ]);
    expect(listedChoices(mixed, 'codex')).toEqual([{ model: 'gpt-5', connectionId: A }]);
    expect(isModelUnavailable(mixed, 'claude-code', { model: 'opus', connectionId: SUB })).toBe(
      false,
    );
  });

  it('puts the owner’s own plan in a section of the new-task menu that says how its sign-in goes', () => {
    const picker = modelPicker(mixed, listedChoices(mixed, 'claude-code'), NO_MODEL, () => {}, t, {
      grouped: true,
    });
    const sonnet = choiceKey({ model: 'sonnet', connectionId: C });
    const planSonnet = choiceKey({ model: 'sonnet', connectionId: SUB });
    expect(picker.options).toEqual([sonnet, 'opus', planSonnet]);
    // Under its heading a plan's model goes by its id: the heading, and the
    // badge beside the control once it is chosen, say which plan.
    expect(picker.optionGroups).toEqual({
      [sonnet]: 'Your connection · Gamma',
      opus: 'Your Claude plan',
      [planSonnet]: 'Your Claude plan',
    });
    // Claude Code's sign-in is never kept: every task asks for one before it starts.
    expect(picker.groupNotes).toEqual({
      'Your Claude plan':
        'Sign in to use: you sign in before Claude Code starts, in the task’s Terminal tab. Each task signs in on its own.',
    });
    expect(picker.optionLabels).toEqual({
      [sonnet]: 'sonnet · Gamma',
      opus: 'opus',
      [planSonnet]: 'sonnet',
    });
    // A follow-up's menu has the headings, says nothing of a sign-in its chat
    // does itself, and keeps a plan's label whole.
    const turn = modelPicker(mixed, listedChoices(mixed, 'claude-code'), NO_MODEL, () => {}, t);
    expect(turn.optionGroups?.opus).toBe('Your Claude plan');
    expect(turn).not.toHaveProperty('groupNotes');
    expect(turn.optionLabels.opus).toBe('opus · your Claude plan');
  });

  it('keeps a kept plan model that cannot run here out of the plan’s section', () => {
    // The plan stopped offering haiku to this agent. It stays first and marked,
    // with no heading of its own, so the plan's heading is shown once.
    const kept = { model: 'haiku', connectionId: SUB };
    const picker = modelPicker(mixed, listedChoices(mixed, 'claude-code'), kept, () => {}, t, {
      grouped: true,
    });
    const sonnet = choiceKey({ model: 'sonnet', connectionId: C });
    const planSonnet = choiceKey({ model: 'sonnet', connectionId: SUB });
    expect(picker.options).toEqual(['haiku', sonnet, 'opus', planSonnet]);
    expect(picker.optionLabels.haiku).toBe('haiku · your Claude plan (unavailable)');
    expect(picker.optionGroups).toEqual({
      [sonnet]: 'Your connection · Gamma',
      opus: 'Your Claude plan',
      [planSonnet]: 'Your Claude plan',
    });
  });

  it('offers a conversation’s turns only the kind of source it runs on', () => {
    const listed = (inherited: { model: string; connectionId: string }) => {
      const picker = turnModelPicker(mixed, 'claude-code', inherited, () => {}, t, inherited)!;
      return picker.options.map((key) => picker.optionLabels[key]);
    };
    expect(listed({ model: 'sonnet', connectionId: C })).toEqual(['sonnet · Gamma']);
    expect(listed({ model: 'opus', connectionId: SUB })).toEqual([
      'opus · your Claude plan',
      'sonnet · your Claude plan',
    ]);
  });
});
