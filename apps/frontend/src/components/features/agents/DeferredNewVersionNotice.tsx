import { useEffect, useState } from 'react';
import { onDemand } from '@/lib/onDemand';
import { whenIdle } from '@/lib/whenIdle';

const Notice = onDemand(
  () => import('./NewVersionNotice').then((module) => module.NewVersionNotice),
  () => null,
);

/** Loaded once the page has opened, and so well before a deployment can take its script away. */
export function DeferredNewVersionNotice() {
  const [idle, setIdle] = useState(false);
  useEffect(() => whenIdle(() => setIdle(true)), []);
  return idle ? <Notice /> : null;
}
