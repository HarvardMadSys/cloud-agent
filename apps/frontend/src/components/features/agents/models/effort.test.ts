import { describe, expect, it } from 'vitest';
import type { AgentConfigApi, ModelEffortOfferApi } from '@/lib/api/agents';
import { composerOverrides } from '@/components/features/agents/composer/ConversationComposer';
import {
  effortFits,
  effortLabel,
  effortList,
  effortOffer,
  effortOverride,
  PLAN_AUTO_ONLY,
} from './effort';
import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';
import { agentConfig } from '@/test/connectionConfig';

const CONNECTION = 'mconn_test';

function config(efforts: Record<string, Record<string, unknown>>): AgentConfigApi {
  return agentConfig({
    repos: [],
    runtimes: ['claude-code', 'pi'],
    github_connected: true,
    github_install_url: null,
    model_connections: [
      {
        id: CONNECTION,
        name: 'Mine',
        models: ['deepseek-like', 'plain'],
        model_runtimes: { 'deepseek-like': ['claude-code', 'pi'], plain: ['claude-code'] },
        // Some cases send what no provider declares, to see it refused.
        model_efforts: efforts as Record<string, Record<string, ModelEffortOfferApi>>,
      },
    ],
  });
}

const declared = config({
  'deepseek-like': {
    'claude-code': { status: 'supported', levels: ['high', 'max'], reason: '' },
    pi: { status: 'unsupported', levels: [], reason: 'agent_cannot_express' },
  },
  plain: { 'claude-code': { status: 'unknown', levels: [], reason: 'not_declared' } },
});

describe('offered reasoning levels', () => {
  it('are the per-agent levels the server derived, not a blanket nothing', () => {
    // The regression: this answered [] for every model on every connection.
    expect(effortOffer(declared, 'claude-code', 'deepseek-like', CONNECTION)).toMatchObject({
      status: 'supported',
      levels: ['high', 'max'],
    });
    expect(effortOffer(declared, 'pi', 'deepseek-like', CONNECTION)?.status).toBe('unsupported');
    expect(effortOffer(declared, 'claude-code', 'plain', CONNECTION)?.status).toBe('unknown');
  });

  it('are nothing for a pair that cannot run, or that the server sent no offer for', () => {
    expect(effortOffer(declared, 'pi', 'plain', CONNECTION)).toBeNull();
    expect(effortOffer(declared, 'claude-code', 'deepseek-like', null)).toBeNull();
    expect(effortOffer(null, 'claude-code', 'deepseek-like', CONNECTION)).toBeNull();
    expect(effortOffer(config({}), 'claude-code', 'deepseek-like', CONNECTION)).toBeNull();
  });

  it('are Auto alone, said as such, for a model on the owner’s own plan with no documented level', () => {
    const plan = agentConfig({
      runtimes: ['claude-code', 'antigravity'],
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
          id: 'sub_antigravity',
          name: 'Google',
          agent: 'Antigravity',
          models: ['gemini-4-neon'],
          model_runtimes: { 'gemini-4-neon': ['antigravity'] },
          model_efforts: {
            'gemini-4-neon': {
              antigravity: {
                status: 'supported',
                levels: ['low', 'high'],
                reason: '',
              },
            },
          },
        },
      ],
    });
    const opus = effortOffer(plan, 'claude-code', 'opus', 'sub_claude-code');
    expect(opus).toEqual(PLAN_AUTO_ONLY);
    expect(effortFits(opus, '')).toBe(true);
    expect(effortFits(opus, 'high')).toBe(false);
    // The vendor's documented levels, where the server sends them.
    expect(effortOffer(plan, 'antigravity', 'gemini-4-neon', 'sub_antigravity')).toMatchObject({
      status: 'supported',
      levels: ['low', 'high'],
    });
    // Another agent cannot run the plan's model at all.
    expect(effortOffer(plan, 'codex', 'opus', 'sub_claude-code')).toBeNull();
  });

  it('fit Auto always, and a level only where declared', () => {
    const offer = effortOffer(declared, 'claude-code', 'deepseek-like', CONNECTION);
    expect(effortFits(offer, '')).toBe(true);
    expect(effortFits(offer, 'max')).toBe(true);
    expect(effortFits(offer, 'low')).toBe(false);
    expect(effortFits(effortOffer(declared, 'claude-code', 'plain', CONNECTION), 'high')).toBe(
      false,
    );
  });
});

describe('reasoning levels on a model the deployment provides', () => {
  const PROVIDED = 'oconn_0123456789abcdef0123456789abcdef';
  const provided = {
    ...declared,
    provided_sources: [
      {
        id: PROVIDED,
        name: 'House models',
        models: ['house-thinker', 'deepseek-like', 'house-plain'],
        model_runtimes: {
          'house-thinker': ['claude-code', 'pi'],
          'deepseek-like': ['claude-code'],
          'house-plain': ['pi'],
        },
        model_efforts: {
          'house-thinker': {
            'claude-code': { status: 'supported', levels: ['low', 'high'], reason: '' },
            pi: { status: 'unknown', levels: [], reason: 'not_declared' },
          },
          'deepseek-like': { 'claude-code': { status: 'supported', levels: ['low'], reason: '' } },
          'house-plain': { pi: { status: 'unknown', levels: [], reason: 'not_read' } },
        },
        model_prices: {},
        model_context_lengths: {},
        model_notes: {},
      },
    ],
  } as AgentConfigApi;

  it('are offered per agent exactly as on the owner’s own connection', () => {
    expect(effortOffer(provided, 'claude-code', 'house-thinker', PROVIDED)).toMatchObject({
      status: 'supported',
      levels: ['low', 'high'],
    });
    expect(effortOffer(provided, 'pi', 'house-thinker', PROVIDED)?.status).toBe('unknown');
    expect(
      effortFits(effortOffer(provided, 'claude-code', 'house-thinker', PROVIDED), 'high'),
    ).toBe(true);
  });

  it('belong to the source, not to a namesake model on another one', () => {
    expect(effortOffer(provided, 'claude-code', 'deepseek-like', PROVIDED)).toMatchObject({
      status: 'supported',
      levels: ['low'],
    });
    expect(effortOffer(provided, 'claude-code', 'deepseek-like', CONNECTION)).toMatchObject({
      status: 'supported',
      levels: ['high', 'max'],
    });
  });

  it('are nothing for an agent that cannot run the model, and unknown when undeclared', () => {
    expect(effortOffer(provided, 'claude-code', 'house-plain', PROVIDED)).toBeNull();
    expect(effortOffer(provided, 'pi', 'house-plain', PROVIDED)).toMatchObject({
      status: 'unknown',
      reason: 'not_read',
    });
    expect(
      effortOffer(provided, 'pi', 'house-thinker', 'oconn_ffffffffffffffffffffffffffffffff'),
    ).toBeNull();
  });
});

describe('a follow-up level against the turn it inherits from', () => {
  it('sends nothing when unchanged, the level when changed, "auto" to clear one', () => {
    expect(effortOverride('high', 'high')).toEqual({});
    expect(effortOverride(undefined, '')).toEqual({});
    expect(effortOverride(undefined, 'max')).toEqual({ reasoning_effort: 'max' });
    expect(effortOverride('high', 'max')).toEqual({ reasoning_effort: 'max' });
    expect(effortOverride('high', '')).toEqual({ reasoning_effort: 'auto' });
  });

  it('travels with the model override', () => {
    const parent = {
      model: 'deepseek-like',
      modelConnectionId: CONNECTION,
      reasoningEffort: 'max',
    };
    const same = { model: 'deepseek-like', connectionId: CONNECTION };
    expect(composerOverrides(parent, same, 'max')).toEqual({});
    expect(composerOverrides(parent, same, '')).toEqual({ reasoning_effort: 'auto' });
    expect(composerOverrides(parent, { model: 'plain', connectionId: CONNECTION }, '')).toEqual({
      model: 'plain',
      model_connection_id: CONNECTION,
      reasoning_effort: 'auto',
    });
  });
});

describe('level names', () => {
  const english: Translator = (key, vars) => translate('en', key, vars);
  const chinese: Translator = (key, vars) => translate('zh-CN', key, vars);
  const every = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];

  it('names every level in sentence case, in each language', async () => {
    expect(every.map((level) => effortLabel(level, english))).toEqual([
      'None',
      'Minimal',
      'Low',
      'Medium',
      'High',
      'Extra high',
      'Max',
    ]);
    await loadDictionary('zh-CN');
    expect(every.map((level) => effortLabel(level, chinese))).toEqual([
      '无',
      '极低',
      '低',
      '中',
      '高',
      '超高',
      '最高',
    ]);
    expect(effortLabel('auto', chinese)).toBe('自动');
  });

  it('shows a level it has no name for as sent', () => {
    expect(effortLabel('turbo', english)).toBe('turbo');
  });

  it('lists Auto first, as the Reasoning menu does', () => {
    expect(effortList(['high', 'max'], english)).toBe('Auto, High, Max');
    expect(effortList([], english)).toBe('Auto');
  });
});
