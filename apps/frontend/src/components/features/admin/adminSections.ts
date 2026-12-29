interface AdminSection {
  key: string;
  label: string;
  href: string;
}

/** The name of the sections' navigation. */
export const ADMIN_SECTIONS_LABEL = 'Admin sections';

export const ADMIN_SECTION_GROUPS: { name?: string; sections: AdminSection[] }[] = [
  {
    sections: [
      { key: 'overview', label: 'Overview', href: '/admin' },
      { key: 'users', label: 'Users', href: '/admin/users' },
    ],
  },
  {
    name: 'Infrastructure',
    sections: [
      // The address predates the name; `/admin/servers` redirects here.
      { key: 'servers', label: 'Servers', href: '/admin/hosts' },
      { key: 'sandboxes', label: 'Sandboxes', href: '/admin/sandboxes' },
      { key: 'agents', label: 'Agents', href: '/admin/agents' },
      { key: 'models', label: 'Models', href: '/admin/models' },
    ],
  },
  {
    name: 'Monitoring',
    sections: [
      { key: 'activity', label: 'Activity', href: '/admin/activity' },
      { key: 'usage', label: 'Usage', href: '/admin/usage' },
      { key: 'measurements', label: 'Measurements', href: '/admin/measurements' },
    ],
  },
  {
    name: 'Administration',
    sections: [
      { key: 'security', label: 'Security', href: '/admin/security' },
      { key: 'audit', label: 'Audit log', href: '/admin/audit' },
      { key: 'database', label: 'Database', href: '/admin/database' },
      { key: 'settings', label: 'Settings', href: '/admin/settings' },
    ],
  },
];

/** What an admin page says it belongs to. `notFound` is no section. */
export type AdminSectionKey =
  | 'overview'
  | 'users'
  | 'servers'
  | 'sandboxes'
  | 'agents'
  | 'models'
  | 'runs'
  | 'activity'
  | 'usage'
  | 'measurements'
  | 'security'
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

/** The section that marks the admin page at `pathname`, or null at an address that matches none. */
export function adminSectionAt(pathname: string): { key: AdminSectionKey; label: string } | null {
  // A trailing slash is the same address.
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  const segment = path.split('/')[2] ?? '';
  const key = PAGE_SECTIONS[segment] ?? segment;
  // The Overview is /admin itself and marks no page below it.
  const section = ADMIN_SECTION_GROUPS.flatMap((group) => group.sections).find((item) =>
    item.href === '/admin'
      ? path === '/admin'
      : item.key === key || item.href === `/admin/${segment}`,
  );
  return section ? { key: section.key as AdminSectionKey, label: section.label } : null;
}
