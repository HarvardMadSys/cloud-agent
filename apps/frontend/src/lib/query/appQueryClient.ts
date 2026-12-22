import { QueryClient } from '@tanstack/react-query';

/**
 * The app's one TanStack Query cache, for self-contained server reads (#808).
 *
 * One module value, like the account resources beside it rather than one per
 * provider: a read is shared by every view that shows it, so two views that
 * mount together send one request. `clearAccountResources()` empties it when
 * the session changes, and every key names the account as well, so an answer
 * is never shown to another one.
 *
 * The defaults keep what the hand-written reads did: no automatic retry, and
 * no read on focus or reconnect. A view that mounts reads again, and shows the
 * answer it already has until the new one lands.
 */
export const appQueryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false },
  },
});
