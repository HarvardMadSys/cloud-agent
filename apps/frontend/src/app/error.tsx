'use client';

import { RenderErrorFallback } from '@/components/RenderErrorFallback';

/** Catches what `(agents)/error.tsx` cannot: the shell's own layout and pages outside it. */
export default function RootError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return <RenderErrorFallback reset={reset} />;
}
