// An announcement written and not sent, kept in this tab while its administrator looks elsewhere.
// It goes with a send that succeeds, and with the account's other drafts as it signs out.

const keyOf = (accountId: string) => `admin.announcement.draft.${encodeURIComponent(accountId)}`;

/** What was kept, as it was written, or null. */
export function readAnnouncementDraft(accountId: string | undefined): unknown {
  if (!accountId) return null;
  try {
    return JSON.parse(sessionStorage.getItem(keyOf(accountId)) ?? 'null');
  } catch {
    return null;
  }
}

export function keepAnnouncementDraft(accountId: string | undefined, draft: object): void {
  if (!accountId) return;
  try {
    sessionStorage.setItem(keyOf(accountId), JSON.stringify(draft));
  } catch {
    /* The form works the same without; only leaving it loses the text. */
  }
}

export function clearAnnouncementDraft(accountId: string | undefined): void {
  if (!accountId) return;
  try {
    sessionStorage.removeItem(keyOf(accountId));
  } catch {
    /* Signing out still succeeds when storage is unavailable. */
  }
}
