import { describe, expect, it } from 'vitest';
import { showsAdminSections, sidebarNavigation } from './sidebarNavigation';

const admin = { allowed: true, permissions: ['agent.use', 'agent.admin'] } as Parameters<
  typeof showsAdminSections
>[1];
const member = { allowed: true, permissions: ['agent.use'] } as typeof admin;

describe('showsAdminSections', () => {
  it.each(['/admin', '/admin/users', '/admin/runs/job-1'])(
    'shows them to an administrator at %s',
    (pathname) => expect(showsAdminSections(pathname, admin)).toBe(true),
  );

  it('keeps the task list for an account without agent.admin at an admin address', () => {
    expect(showsAdminSections('/admin/users', member)).toBe(false);
    expect(showsAdminSections('/admin/users', undefined)).toBe(false);
  });

  it.each(['/', '/job-1', '/settings/my-settings', '/administrator'])(
    'keeps the task list off the admin pages, at %s',
    (pathname) => expect(showsAdminSections(pathname, admin)).toBe(false),
  );
});

describe('sidebarNavigation', () => {
  it('puts the settings navigation or the admin sections in the list, with the way back', () => {
    expect(sidebarNavigation({ settings: true, admin: false }, '/job-1')).toEqual({
      settingsNavigation: { backHref: '/job-1' },
    });
    expect(sidebarNavigation({ settings: false, admin: true }, '/job-1')).toEqual({
      adminNavigation: { backHref: '/job-1' },
    });
    expect(sidebarNavigation({ settings: false, admin: false }, '/')).toEqual({});
  });
});
