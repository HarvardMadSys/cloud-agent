// The last good `/config` answer, for a composer that mounts soon after it
// (`useComposerConfig`'s `reuseFor`). Each task's page mounts its own follow-up
// composer, so moving through tasks read `/config` once per task although it
// is the account's and had not changed. Kept per account, dropped when a
// connection changes in this tab or another, and when the latest read fails.
//
// On its own, importing only types and the event's name, so the test setup can
// forget it between tests without loading the modules tests mock.

import type { AgentConfigApi } from '@/lib/api/agents';
import { MODEL_CONNECTIONS_CHANGED } from './modelConnectionEvents';

export interface KeptComposerConfig {
  /** The signed-in account the answer was read for. */
  account: string;
  config: AgentConfigApi;
  /** When the read behind it was sent (epoch milliseconds). */
  sentAt: number;
}

let kept: KeptComposerConfig | null = null;

export function keptComposerConfig(): KeptComposerConfig | null {
  return kept;
}

export function keepComposerConfig(answer: KeptComposerConfig): void {
  kept = answer;
}

/** Forget the kept answer, so the next composer reads. */
export function forgetComposerConfig(): void {
  kept = null;
}

if (typeof window !== 'undefined') {
  // No composer may be mounted when a connection changes, in Settings for one.
  window.addEventListener(MODEL_CONNECTIONS_CHANGED, forgetComposerConfig);
  window.addEventListener('storage', (event) => {
    if (event.key === MODEL_CONNECTIONS_CHANGED) forgetComposerConfig();
  });
}
