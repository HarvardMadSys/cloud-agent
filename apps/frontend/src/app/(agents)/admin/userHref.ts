// Where the admin console links one account. Until each account has a page of
// its own, that is People searched by the account's id, which lists that one
// account. Every link to an account goes through here, so a page of its own
// changes the target in this one place.

/** The admin page that shows one account. */
export function adminUserHref(accountId: string): string {
  return `/admin/users?q=${encodeURIComponent(accountId)}`;
}
