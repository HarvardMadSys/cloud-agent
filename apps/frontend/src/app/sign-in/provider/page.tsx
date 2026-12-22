// Where the sign-in provider sends the browser back. Outside `(agents)`: it runs before there is a
// session.
import { ProviderCallback } from '@/components/features/auth/ProviderCallback';

export default function ProviderSignInCallbackPage() {
  return <ProviderCallback />;
}
