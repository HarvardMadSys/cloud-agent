import { hasAgentPermission } from '@/components/providers/AuthProvider';

/**
 * On an admin page, for an administrator; anyone else there is told they need access, beside their
 * tasks.
 */
export function showsAdminSections(
  pathname: string,
  access: Parameters<typeof hasAgentPermission>[0],
): boolean {
  const onAdmin = pathname === '/admin' || pathname.startsWith('/admin/');
  return onAdmin && hasAgentPermission(access, 'agent.admin');
}

/** What stands in the task list's place, if anything. */
export function sidebarNavigation(
  on: { settings: boolean; admin: boolean },
  backHref: string,
): { settingsNavigation?: { backHref: string }; adminNavigation?: { backHref: string } } {
  if (on.settings) return { settingsNavigation: { backHref } };
  if (on.admin) return { adminNavigation: { backHref } };
  return {};
}
