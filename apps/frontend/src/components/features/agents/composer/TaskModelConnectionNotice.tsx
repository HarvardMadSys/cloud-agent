import { PartWaiting } from '@/components/ui/PartWaiting';
import type { AgentConfigApi } from '@/lib/api/agents';
import { onDemand } from '@/lib/onDemand';

const Notice = onDemand<{ config: AgentConfigApi }>(
  () => import('./ModelConnectionNotice').then((module) => module.ModelConnectionNotice),
  (_, waiting) => (waiting.retry ? <PartWaiting {...waiting} /> : null),
);

/** The notice on a task's page, which rarely needs it: its code is read once it does. */
export function TaskModelConnectionNotice({ config }: { config: AgentConfigApi | null }) {
  return config?.model_connection_required ? <Notice config={config} /> : null;
}
