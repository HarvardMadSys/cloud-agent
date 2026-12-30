import type { AgentConfigApi, AgentPluginInputApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { validPluginForRuntime } from '@/components/features/agents/pluginConfiguration';

/**
 * Whether the chosen agent takes plugins, and whether the plugins chosen stop a new task.
 * `pluginBlockedReason` says why, whether or not any is chosen.
 */
export function pluginGate(
  config: AgentConfigApi | null,
  runtime: string,
  plugins: AgentPluginInputApi[],
  t: Translator,
) {
  const pluginsSupported = config?.plugin_runtimes.includes(runtime) ?? false;
  const incompatiblePlugins = plugins.some((plugin) => !validPluginForRuntime(runtime, plugin));
  const pluginBlockedReason = !pluginsSupported
    ? t('plugins.unsupported', { runtime })
    : incompatiblePlugins
      ? t('plugins.incompatible', { runtime })
      : undefined;
  const pluginsBlocked = plugins.length > 0 && (!pluginsSupported || incompatiblePlugins);
  return { pluginsSupported, pluginBlockedReason, pluginsBlocked };
}
