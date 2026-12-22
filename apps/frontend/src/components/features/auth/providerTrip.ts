// A trip to the deployment's sign-in provider, noted in this tab's session storage just before the
// browser leaves and read once at `/sign-in/provider`. It holds a path inside this app, never a
// code or a state.
import { safeReturnTo } from '@/lib/auth/signin';

const KEY = 'auth.provider.trip';
/** The server's state lasts ten minutes; a little longer for a slow provider page. */
const MAX_AGE_MS = 15 * 60 * 1000;

/** `again` signs an account in once more to confirm a change to itself. */
type ProviderTripKind = 'sign_in' | 'link' | 'again';

export interface ProviderTrip {
  kind: ProviderTripKind;
  /** Where a sign-in lands with Agent use, or the Account page a link or `again` started on. */
  returnTo: string;
}

export function rememberProviderTrip(trip: ProviderTrip): void {
  try {
    window.sessionStorage.setItem(
      KEY,
      JSON.stringify({ kind: trip.kind, returnTo: safeReturnTo(trip.returnTo), at: Date.now() }),
    );
  } catch {
    // Without storage the trip still works; it just ends on the default page.
  }
}

/** The trip this tab started, if recent, and only once. */
export function takeProviderTrip(): ProviderTrip | null {
  try {
    const raw = window.sessionStorage.getItem(KEY);
    window.sessionStorage.removeItem(KEY);
    if (!raw) return null;
    const saved = JSON.parse(raw) as { kind?: unknown; returnTo?: unknown; at?: unknown };
    if (typeof saved.at !== 'number' || Date.now() - saved.at > MAX_AGE_MS) return null;
    if (saved.kind !== 'sign_in' && saved.kind !== 'link' && saved.kind !== 'again') {
      return null;
    }
    const returnTo = typeof saved.returnTo === 'string' ? saved.returnTo : undefined;
    return { kind: saved.kind, returnTo: safeReturnTo(returnTo) };
  } catch {
    return null;
  }
}

/** Leave the callback page by replacing it, so Back does not return to a spent code. */
export function leaveCallback(url: string): void {
  window.location.replace(url);
}

const LINKED_PARAM = 'provider';
const LINKED_VALUE = 'linked';

/** The Account page a link started on, saying once that the link was made. */
export function linkedAddress(path: string): string {
  return `${path}?${new URLSearchParams({ [LINKED_PARAM]: LINKED_VALUE })}`;
}

export function arrivedLinked(): boolean {
  if (typeof window === 'undefined') return false;
  return new URLSearchParams(window.location.search).get(LINKED_PARAM) === LINKED_VALUE;
}

/** Take the flag out of the address, so a refresh does not say it again. */
export function clearLinkedFlag(): void {
  const url = new URL(window.location.href);
  if (!url.searchParams.has(LINKED_PARAM)) return;
  url.searchParams.delete(LINKED_PARAM);
  window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`);
}
