/** Where the setup of servers was kept without its account. A tab open since then may have it. */
const OF_NOBODY = 'cloud-agent:automatic-server-setup:';

/**
 * Forgets what an account typed in the forms of Admin, or in one of them. It goes by the names that
 * `tabDraft` gives, since every page loads this and only Admin needs the forms' own code.
 */
export function clearAdminDrafts(accountId: string | undefined, form = ''): void {
  const own = `.draft.${encodeURIComponent(accountId ?? '')}`;
  try {
    for (const key of Object.keys(sessionStorage))
      if (key.startsWith(OF_NOBODY) || (key.startsWith(`admin.${form}`) && key.endsWith(own)))
        sessionStorage.removeItem(key);
  } catch {
    /* Signing out still succeeds when storage is unavailable. */
  }
}
