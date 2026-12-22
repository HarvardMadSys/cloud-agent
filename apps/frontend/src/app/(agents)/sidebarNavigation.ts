import { hasAgentPermission } from '@/components/providers/AuthProvider';

/**
 * Whether the admin sections replace the task list: on an admin page, for an
 * administrator. Anyone else at an admin address is told they need access,
 * beside their tasks.
 */
export function showsAdminSections(
  pathname: string,
  access: Parameters<typeof hasAgentPermission>[0],
): boolean {
  const onAdmin = pathname === '/admin' || pathname.startsWith('/admin/');
  return onAdmin && hasAgentPermission(access, 'agent.admin');
}

/**
 * What stands in the task list's place: the settings navigation on a settings
 * page, the admin sections on an admin page, and nothing anywhere else. Each
 * leads back to the task the reader left.
 */
export function sidebarNavigation(
  on: { settings: boolean; admin: boolean },
  backHref: string,
): { settingsNavigation?: { backHref: string }; adminNavigation?: { backHref: string } } {
  if (on.settings) return { settingsNavigation: { backHref } };
  if (on.admin) return { adminNavigation: { backHref } };
  return {};
}
