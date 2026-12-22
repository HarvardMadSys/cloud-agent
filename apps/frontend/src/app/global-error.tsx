'use client';

import '../styles/globals.css';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { RenderErrorFallback } from '@/components/RenderErrorFallback';

/**
 * Shown when the root layout itself throws, so no provider or theme script is above it. The
 * stylesheet is imported here because a layout that failed on the server never put its own on the
 * page.
 */
export default function GlobalError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <html lang="en" className="h-full">
      <body className="flex min-h-screen flex-col bg-surface-muted font-sans text-foreground antialiased">
        <LocaleProvider>
          <RenderErrorFallback reset={reset} />
        </LocaleProvider>
      </body>
    </html>
  );
}
