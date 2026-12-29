// What an administrator typed to prepare servers, by account, kept in this tab until the run it was
// sent with ends. The control plane keeps a run that reached it. This is for one that did not.

const keyOf = (accountId: string) => `admin.server-setup.draft.${encodeURIComponent(accountId)}`;

/** Where it was kept without the account. A tab that is open since then may still have it. */
const OF_NOBODY = 'cloud-agent:automatic-server-setup:';

function dropOfNobody() {
  for (const key of Object.keys(sessionStorage))
    if (key.startsWith(OF_NOBODY)) sessionStorage.removeItem(key);
}

/** What was kept, as it was written, or null. */
export function readSetupDraft(accountId: string | undefined): unknown {
  try {
    dropOfNobody();
    return accountId ? JSON.parse(sessionStorage.getItem(keyOf(accountId)) ?? 'null') : null;
  } catch {
    return null;
  }
}

export function keepSetupDraft(accountId: string | undefined, draft: object): void {
  if (!accountId) return;
  try {
    sessionStorage.setItem(keyOf(accountId), JSON.stringify(draft));
  } catch {
    /* Servers are prepared the same without; only a reload loses the text. */
  }
}

export function clearSetupDraft(accountId: string | undefined): void {
  try {
    dropOfNobody();
    if (accountId) sessionStorage.removeItem(keyOf(accountId));
  } catch {
    /* Signing out still succeeds when storage is unavailable. */
  }
}
