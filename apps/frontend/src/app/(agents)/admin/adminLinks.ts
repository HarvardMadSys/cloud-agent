/**
 * Where an admin page links a person or a sandbox. One place, so a page of
 * its own for each person can take over the link without touching its callers.
 */

/** A person's account: People finds it by its ID and holds its actions. */
export function adminUserHref(accountId: string): string {
  return `/admin/users?q=${encodeURIComponent(accountId)}`;
}

/** A sandbox's details. */
export function adminSandboxHref(sandboxId: string): string {
  return `/admin/sandboxes/${encodeURIComponent(sandboxId)}`;
}
