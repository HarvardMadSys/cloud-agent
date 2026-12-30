import type { AgentRunnerHost } from '@/lib/api/admin';

/** A server as the admin pages name it, with the host that speaks for it. */
export interface NamedHost {
  name: string;
  host: AgentRunnerHost;
}
