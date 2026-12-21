/**
 * Where an admin page links an account: Users, searched for the account's
 * id, which Users matches by its prefix. The one place to change when
 * accounts have a page of their own.
 */
export function adminUserHref(accountId: string): string {
  return `/admin/users?q=${encodeURIComponent(accountId)}`;
}
