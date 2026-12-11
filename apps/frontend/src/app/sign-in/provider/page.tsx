// Where the deployment's sign-in provider sends the browser back, at the
// address the provider is configured with (`<web app URL>/sign-in/provider`).
// Outside the `(agents)` group: it runs before there is a session.
import { Suspense } from 'react';
import { ProviderCallback } from '@/components/features/auth/ProviderCallback';

export default function ProviderSignInCallbackPage() {
  return (
    <Suspense fallback={null}>
      <ProviderCallback />
    </Suspense>
  );
}
