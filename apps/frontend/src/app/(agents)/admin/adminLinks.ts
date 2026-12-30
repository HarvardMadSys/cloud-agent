export function adminUserHref(accountId: string): string {
  return `/admin/users/${encodeURIComponent(accountId)}`;
}

export function adminSandboxHref(sandboxId: string): string {
  return `/admin/sandboxes/${encodeURIComponent(sandboxId)}`;
}

/** The section of Security that deletes old sign-in records. The rules for sign-up link to it. */
export const SIGN_IN_RECORDS_ID = 'sign-in-records';
