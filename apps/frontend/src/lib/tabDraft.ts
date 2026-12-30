/**
 * What an account typed in one form of Admin and has not sent, kept in this tab. `clearAdminDrafts`
 * forgets it as the account signs out. Without the tab's storage nothing fails: only leaving the
 * form loses the text.
 */
export function tabDraft(form: string) {
  const stored = (accountId: string | undefined, access: (key: string) => unknown) => {
    try {
      return accountId ? access(`admin.${form}.draft.${encodeURIComponent(accountId)}`) : null;
    } catch {
      return null;
    }
  };
  return {
    /** What was kept, as it was written, or null. */
    read: (accountId: string | undefined): unknown =>
      stored(accountId, (key) => JSON.parse(sessionStorage.getItem(key) ?? 'null')),
    keep: (accountId: string | undefined, draft: object) =>
      void stored(accountId, (key) => sessionStorage.setItem(key, JSON.stringify(draft))),
    clear: (accountId: string | undefined) =>
      void stored(accountId, (key) => sessionStorage.removeItem(key)),
  };
}
