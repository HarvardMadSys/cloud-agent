/** One admin section: what marks it current, its name in the list, and its address. */
export interface AdminSection {
  key: string;
  label: string;
  href: string;
}

/**
 * The admin sections in the order the sidebar lists them, in groups: the
 * Overview, then what an administrator governs (accounts, usage and the audit
 * log), the servers the work runs on, the diagnostics, then Settings. A named group shows its name
 * above its sections; the others show their sections alone.
 */
export const ADMIN_SECTION_GROUPS: { name?: string; sections: AdminSection[] }[] = [
  {
    sections: [
      { key: 'overview', label: 'Overview', href: '/admin' },
      { key: 'users', label: 'Users', href: '/admin/users' },
      { key: 'usage', label: 'Usage', href: '/admin/usage' },
      { key: 'audit', label: 'Audit log', href: '/admin/audit' },
    ],
  },
  {
    name: 'Infrastructure',
    sections: [
      // The address predates the name; `/admin/servers` redirects here.
      { key: 'servers', label: 'Servers', href: '/admin/hosts' },
      { key: 'sandboxes', label: 'Sandboxes', href: '/admin/sandboxes' },
    ],
  },
  {
    name: 'Diagnostics',
    sections: [
      { key: 'activity', label: 'Activity', href: '/admin/activity' },
      { key: 'measurements', label: 'Measurements', href: '/admin/measurements' },
      { key: 'database', label: 'Database', href: '/admin/database' },
    ],
  },
  { sections: [{ key: 'settings', label: 'Settings', href: '/admin/settings' }] },
];

/** What an admin page says it belongs to. `runs` is Activity's; `notFound` is no section. */
export type AdminSectionKey =
  | 'overview'
  | 'users'
  | 'servers'
  | 'sandboxes'
  | 'runs'
  | 'activity'
  | 'usage'
  | 'measurements'
  | 'settings'
  | 'database'
  | 'audit'
  | 'notFound';

/** Addresses whose pages mark another section: a session and a turn are Activity's. */
const PAGE_SECTIONS: Record<string, string> = {
  conversations: 'activity',
  sessions: 'activity',
  runs: 'activity',
};

/**
 * The section that marks the admin page at `pathname`, with its name, or null
 * at an address that matches no section. The sidebar marks its current link
 * with it, and so does a page shown in place of the one asked for, such as the
 * notice that the service cannot be reached.
 */
export function adminSectionAt(pathname: string): { key: AdminSectionKey; label: string } | null {
  // A trailing slash is the same address.
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  const segment = path.split('/')[2] ?? '';
  const key = PAGE_SECTIONS[segment] ?? segment;
  // The Overview is /admin itself and marks no page below it, so it is found
  // only there: `/admin/overview` and an unknown address find none.
  const section = ADMIN_SECTION_GROUPS.flatMap((group) => group.sections).find((item) =>
    item.href === '/admin'
      ? path === '/admin'
      : item.key === key || item.href === `/admin/${segment}`,
  );
  // Every section's key is one `AdminSectionKey` holds.
  return section ? { key: section.key as AdminSectionKey, label: section.label } : null;
}
