import { describe, expect, it } from 'vitest';
import type { AgentConfigApi, ProvidedModelSourceApi } from '@/lib/api/agents/config';
import { translate } from '@/lib/i18n/translate';
import {
  agentConfig,
  providedSource,
  TEST_PROVIDED,
  undeclaredEfforts,
} from '@/test/connectionConfig';
import { providedFacts, providedNote } from './modelMenu';
import { choiceKey, listedChoices, modelPicker, NO_MODEL, turnModelPicker } from './modelSource';

// What a Model menu says beside its models: each source's heading, the
// administrator's note on a provided model, and, in the new-task menu, how a
// plan's sign-in goes. Beside those, a provided model shows only the context
// size and prices its provider lists.

const t = (key: Parameters<typeof translate>[1], vars?: Record<string, string | number>) =>
  translate('en', key, vars);
const OWN = 'mconn_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';

/** A provided source with three models, two of them noted, and one connection of the owner's. */
function described(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    runtimes: ['claude-code', 'codex', 'grok'],
    provided_sources: [
      providedSource(['qwen3.6-35b', 'glm-5.4', 'minimax-m3.1-flash'], {
        name: 'Campus',
        model_notes: {
          'qwen3.6-35b': { description: 'Fast', recommended: false },
          'glm-5.4': { description: 'Strongest', recommended: true },
        },
      }),
    ],
    model_connections: [
      {
        id: OWN,
        name: 'My key',
        models: ['gpt-6'],
        model_runtimes: { 'gpt-6': ['codex'] },
        model_efforts: undeclaredEfforts({ 'gpt-6': ['codex'] }),
      },
    ],
    ...overrides,
  });
}

function menu(config: AgentConfigApi, runtime = 'codex', keptSignIns?: ReadonlySet<string> | null) {
  return modelPicker(config, listedChoices(config, runtime), NO_MODEL, () => {}, t, {
    grouped: true,
    keptSignIns,
  });
}

describe('a Model menu’s headings, descriptions and tags', () => {
  it('heads every source, describes a provided model in its administrator’s words, and tags the one recommended', () => {
    const picker = menu(described());
    expect(picker.options).toEqual(['qwen3.6-35b', 'glm-5.4', 'minimax-m3.1-flash', 'gpt-6']);
    expect(picker.optionGroups).toEqual({
      'qwen3.6-35b': 'Included · Campus',
      'glm-5.4': 'Included · Campus',
      'minimax-m3.1-flash': 'Included · Campus',
      'gpt-6': 'Your connection · My key',
    });
    // A model with no note says nothing more, and neither does the owner's own.
    expect(picker.optionNotes).toEqual({ 'qwen3.6-35b': 'Fast', 'glm-5.4': 'Strongest' });
    expect(picker.optionTags).toEqual({ 'glm-5.4': 'Recommended' });
    // The labels stay the models' ids: what is said about a model is not its name.
    expect(picker.options.map((key) => picker.optionLabels[key])).toEqual(picker.options);
  });

  it('says nothing beside a model where the administrator said nothing', () => {
    const picker = menu(described({ provided_sources: [providedSource(['qwen3.6-35b'])] }));
    expect(picker.optionGroups).toEqual({
      'qwen3.6-35b': 'Included · House models',
      'gpt-6': 'Your connection · My key',
    });
    expect(picker).not.toHaveProperty('optionNotes');
    expect(picker).not.toHaveProperty('optionTags');
    expect(providedNote(described(), { model: 'gpt-6', connectionId: OWN })).toBeUndefined();
    expect(providedNote(described(), { model: 'glm-5.4', connectionId: TEST_PROVIDED })).toEqual({
      description: 'Strongest',
      recommended: true,
    });
  });

  it('describes and tags a follow-up’s models too, and leaves an unavailable kept model unheaded', () => {
    const config = described();
    const inherited = { model: 'retired', connectionId: TEST_PROVIDED };
    const picker = turnModelPicker(config, 'codex', inherited, () => {}, t, inherited)!;
    const kept = choiceKey(inherited);
    expect(picker.options[0]).toBe('retired');
    expect(picker.optionGroups).not.toHaveProperty(kept);
    expect(picker.optionGroups).not.toHaveProperty('retired');
    expect(picker.optionGroups?.['glm-5.4']).toBe('Included · Campus');
    expect(picker.optionNotes?.['glm-5.4']).toBe('Strongest');
    expect(picker.optionTags).toEqual({ 'glm-5.4': 'Recommended' });
  });
});

describe('what a provider lists for a provided model', () => {
  const listed = (overrides: Partial<ProvidedModelSourceApi>) =>
    described({
      provided_sources: [
        providedSource(['qwen3.6-35b', 'glm-5.4', 'minimax-m3.1-flash', 'free-1'], overrides),
      ],
    });
  const FACTS = {
    model_prices: {
      'qwen3.6-35b': { input_price: 300_000, output_price: 1_200_000 },
      'free-1': { input_price: 0, output_price: 0 },
    },
    model_context_lengths: { 'qwen3.6-35b': 200_000, 'glm-5.4': 1_000_000 },
  };

  it('shows each part the listing gives, a price of zero included, and leaves the rest out', () => {
    const picker = menu(listed(FACTS));
    expect(picker.optionFacts).toEqual({
      'qwen3.6-35b': '200k context · $0.30 in / $1.20 out per 1M tokens',
      'glm-5.4': '1M context',
      'free-1': '$0.00 in / $0.00 out per 1M tokens',
    });
    // The owner's own models are in the same list, so the note names the ones it is about.
    expect(picker.options).toContain('gpt-6');
    expect(picker.factsNote).toBe(
      'For included models, context sizes and prices are the provider’s listed values, and this deployment pays. An agent may use a smaller window on these models: Claude Code uses at most 200k.',
    );
    // The labels stay the models' ids.
    expect(picker.options.map((key) => picker.optionLabels[key])).toEqual(picker.options);
  });

  it('says nothing, and explains nothing, where the listing gives neither', () => {
    const picker = menu(listed({}));
    expect(picker).not.toHaveProperty('optionFacts');
    expect(picker).not.toHaveProperty('factsNote');
  });

  it('says nothing of the same name on the owner’s own connection', () => {
    const config = listed({ ...FACTS, model_context_lengths: { 'gpt-6': 8_192 } });
    expect(providedFacts(config, { model: 'gpt-6', connectionId: OWN }, t)).toBe('');
  });

  it('keeps them in a follow-up’s menu, and off a kept model no longer offered', () => {
    const config = listed({
      ...FACTS,
      model_context_lengths: { ...FACTS.model_context_lengths, retired: 8_192 },
    });
    const inherited = { model: 'retired', connectionId: TEST_PROVIDED };
    const picker = turnModelPicker(config, 'codex', inherited, () => {}, t, inherited)!;
    expect(picker.optionFacts?.['glm-5.4']).toBe('1M context');
    expect(picker.optionFacts).not.toHaveProperty('retired');
  });
});

describe('a plan’s sign-in in the new-task Model menu', () => {
  const plans = (overrides: Partial<AgentConfigApi> = {}) =>
    described({
      sign_in_only_runtimes: ['grok'],
      kept_sign_in_runtimes: ['codex', 'grok'],
      subscription_sources: [
        {
          id: 'sub_claude-code',
          name: 'Claude',
          agent: 'Claude Code',
          models: ['opus'],
          model_runtimes: { opus: ['claude-code'] },
          model_efforts: {},
        },
        {
          id: 'sub_grok',
          name: 'Grok',
          agent: 'Grok Build',
          models: ['grok-4.7'],
          model_runtimes: { 'grok-4.7': ['grok'] },
          model_efforts: {},
        },
      ],
      ...overrides,
    });

  it('says a never-kept sign-in comes before the agent starts, in each task', () => {
    expect(menu(plans(), 'claude-code', new Set()).groupNotes).toEqual({
      'Your Claude plan':
        'Sign in to use: you sign in before Claude Code starts, in the task’s Terminal tab. Each task signs in on its own.',
    });
  });

  it('says whether a kept sign-in is there, and what comes next when it is not', () => {
    expect(menu(plans(), 'grok', new Set(['grok'])).groupNotes).toEqual({
      'Your Grok plan': 'Signed in: your tasks start with the sign-in kept from an earlier task.',
    });
    expect(menu(plans(), 'grok', new Set(['codex'])).groupNotes).toEqual({
      'Your Grok plan':
        'Sign in to use: you sign in before Grok Build starts, in the task’s Terminal tab. Your later tasks then start signed in.',
    });
    // Not read yet, or not readable: nothing is claimed either way.
    expect(menu(plans(), 'grok', null).groupNotes).toEqual({
      'Your Grok plan':
        'If Grok Build is not signed in yet, you sign in before it starts, in the task’s Terminal tab.',
    });
  });
});
