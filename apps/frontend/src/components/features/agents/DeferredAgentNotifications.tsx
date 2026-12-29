import { onceIdle } from '@/lib/onDemand';

/** Desktop notifications: what ends or asks once the page is open, not what it opened with. */
export const DeferredAgentNotifications = onceIdle(() =>
  import('./AgentNotifications').then((module) => module.AgentNotifications),
);
