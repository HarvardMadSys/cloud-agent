import { describe, expect, it } from 'vitest';

import type { Translator } from '@/lib/i18n/translate';
import { agentConfig } from '@/test/connectionConfig';
import { pluginGate } from './pluginGate';

const t: Translator = (key, vars) => `${key} ${JSON.stringify(vars)}`;

const config = agentConfig({ plugin_runtimes: ['claude-code', 'pi'] });
const NATIVE = { plugin: 'review@market', marketplace: 'owner/market' };
const NPM = { plugin: '@scope/plugin@1.2.3' };

describe('pluginGate', () => {
  it('reads every runtime as taking no plugins before the config arrives', () => {
    expect(pluginGate(null, 'claude-code', [], t)).toEqual({
      pluginsSupported: false,
      pluginBlockedReason: 'plugins.unsupported {"runtime":"claude-code"}',
      pluginsBlocked: false,
    });
    expect(pluginGate(null, 'claude-code', [NATIVE], t).pluginsBlocked).toBe(true);
  });

  it('gives a runtime that takes no plugins a reason, and blocks only when some are chosen', () => {
    expect(pluginGate(config, 'codex', [], t)).toEqual({
      pluginsSupported: false,
      pluginBlockedReason: 'plugins.unsupported {"runtime":"codex"}',
      pluginsBlocked: false,
    });
    expect(pluginGate(config, 'codex', [NATIVE], t)).toEqual({
      pluginsSupported: false,
      pluginBlockedReason: 'plugins.unsupported {"runtime":"codex"}',
      pluginsBlocked: true,
    });
  });

  it('says so and blocks when a chosen plugin is in another runtime’s format', () => {
    expect(pluginGate(config, 'pi', [NATIVE], t)).toEqual({
      pluginsSupported: true,
      pluginBlockedReason: 'plugins.incompatible {"runtime":"pi"}',
      pluginsBlocked: true,
    });
    expect(pluginGate(config, 'claude-code', [NATIVE, NPM], t)).toEqual({
      pluginsSupported: true,
      pluginBlockedReason: 'plugins.incompatible {"runtime":"claude-code"}',
      pluginsBlocked: true,
    });
  });

  it('lets plugins that fit the runtime through, and none at all', () => {
    for (const [runtime, plugins] of [
      ['claude-code', [NATIVE]],
      ['pi', [NPM]],
      ['pi', []],
    ] as const) {
      expect(pluginGate(config, runtime, [...plugins], t)).toEqual({
        pluginsSupported: true,
        pluginBlockedReason: undefined,
        pluginsBlocked: false,
      });
    }
  });
});
