// The last good `/config` answer, for a composer that mounts after it
// (`useComposerConfig`'s `reuseFor`). New task and each task's page mount a
// composer of their own, so without it each one waited for an answer that is
// the account's and had seldom changed.
//
// It is dropped when a model connection changes in this tab or another, when
// GitHub is disconnected in this tab, when the latest read fails, and with
// everything else of the account when the session changes
// (`clearAccountResources()`). Any other change reaches the composer with its
// next read.
//
// It has a key of its own, not `useAgentConfig`'s: the cache stamps that
// entry when its answer lands, and a composer has to know when the read was
// sent.

import type { AgentConfigApi } from '@/lib/api/agents';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { onModelConnectionsChanged } from '@/lib/api/modelConnectionEvents';

export interface KeptComposerConfig {
  config: AgentConfigApi;
  /**
   * When the read behind it was sent (epoch milliseconds); `-Infinity` for an answer without some
   * of the repositories, which stands in for no read.
   */
  sentAt: number;
}

const KEY = 'composer-config';

// Nothing observes the entry between two composers, and a reader can stay on a task for hours.
appQueryClient.setQueryDefaults([KEY], { gcTime: Infinity });

export function keptComposerConfig(account: string): KeptComposerConfig | null {
  return appQueryClient.getQueryData<KeptComposerConfig>([KEY, account]) ?? null;
}

export function keepComposerConfig(account: string, answer: KeptComposerConfig): void {
  appQueryClient.setQueryData<KeptComposerConfig>([KEY, account], answer);
}

/** Forget the kept answer, so the next composer waits for its own. */
export function forgetComposerConfig(): void {
  appQueryClient.removeQueries({ queryKey: [KEY] });
}

// No composer may be mounted when a connection changes, in Settings for one.
if (typeof window !== 'undefined') onModelConnectionsChanged(forgetComposerConfig);
