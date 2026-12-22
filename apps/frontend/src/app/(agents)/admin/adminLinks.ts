export function adminUserHref(accountId: string): string {
  return `/admin/users/${encodeURIComponent(accountId)}`;
}

export function adminSandboxHref(sandboxId: string): string {
  return `/admin/sandboxes/${encodeURIComponent(sandboxId)}`;
}
