'use client';

import { RenderErrorFallback } from '@/components/RenderErrorFallback';

/**
 * Stands in for the page alone, so one value the UI cannot draw leaves the header and sidebar
 * usable; Next clears it on the next navigation.
 */
export default function AgentsError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return <RenderErrorFallback reset={reset} />;
}
