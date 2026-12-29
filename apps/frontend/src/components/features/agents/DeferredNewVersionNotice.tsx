import { onceIdle } from '@/lib/onDemand';

/** Loaded well before a deployment can take its script away. */
export const DeferredNewVersionNotice = onceIdle(() =>
  import('./NewVersionNotice').then((module) => module.NewVersionNotice),
);
