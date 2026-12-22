/**
 * Put a turn of the conversation in the page's address, keeping the query and fragment. Native
 * history, because router.push remounts the dynamic [jobId] segment. Replaced, not added: an
 * address naming an earlier turn moves on to the newest, so Back would only step to a turn the
 * page leaves again.
 */
export function showTurn(jobId: string): void {
  const path = `/${encodeURIComponent(jobId)}`;
  if (window.location.pathname === path) return;
  window.history.replaceState(null, '', `${path}${window.location.search}${window.location.hash}`);
}
