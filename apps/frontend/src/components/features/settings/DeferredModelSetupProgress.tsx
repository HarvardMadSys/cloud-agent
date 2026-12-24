import { onDemand } from '@/lib/onDemand';
import type { ModelSetup } from './modelSetup';

/** Loaded once a setup is offered (`useLoadWhen`), so a press shows it at once. */
export const DeferredModelSetupProgress = onDemand<{ setup: ModelSetup }>(
  () => import('./ModelSetupProgress').then((module) => module.ModelSetupProgress),
  // As tall as what comes.
  () => <div className="h-16" />,
);
