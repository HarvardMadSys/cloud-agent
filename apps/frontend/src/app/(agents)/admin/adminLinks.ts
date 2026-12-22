/**
 * Where an admin page links a person or a sandbox. One place, so every link
 * to an account opens the same page.
 */

/** A person's account: its own page in People, which holds its actions. */
export function adminUserHref(accountId: string): string {
  return `/admin/users/${encodeURIComponent(accountId)}`;
}

/** A sandbox's details. */
export function adminSandboxHref(sandboxId: string): string {
  return `/admin/sandboxes/${encodeURIComponent(sandboxId)}`;
}
