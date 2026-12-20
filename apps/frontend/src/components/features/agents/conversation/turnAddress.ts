/**
 * Put a turn of the conversation in the page's address.
 *
 * A router.push remounts the dynamic [jobId] segment even with scroll:false
 * and a stable JobDetail key. Native history updates Next's usePathname without
 * replacing the page, so the conversation stays on screen while `useAgentJob`
 * loads the turn.
 *
 * The entry is replaced, not added. A conversation's page shows its newest
 * turn, and an address naming an earlier one moves on to the newest when it is
 * read; Back therefore leaves the conversation instead of stepping to a turn
 * the page would only leave again. A reload keeps the address, which names the
 * turn on screen. `suffix` is the query and fragment to keep, if any.
 */
export function showTurn(jobId: string, suffix = ''): void {
  const path = `/${encodeURIComponent(jobId)}`;
  if (window.location.pathname === path) return;
  window.history.replaceState(null, '', `${path}${suffix}`);
}
