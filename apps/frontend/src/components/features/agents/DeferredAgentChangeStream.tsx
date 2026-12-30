import { onDemandUnseen } from '@/lib/onDemand';

/**
 * The owner's change stream, asked for as the page opens. Until it is up, and while its code cannot
 * be had, the page reads on its own clocks.
 */
export const DeferredAgentChangeStream = onDemandUnseen(() =>
  import('./AgentChangeStream').then((module) => module.AgentChangeStream),
);
