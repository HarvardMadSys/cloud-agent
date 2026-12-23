import { describe, expect, it } from 'vitest';
import { showsAdminSections, sidebarNavigation } from './sidebarNavigation';

const admin = { allowed: true, permissions: ['agent.use', 'agent.admin'] } as Parameters<
  typeof showsAdminSections
>[1];
const member = { allowed: true, permissions: ['agent.use'] } as typeof admin;

describe('showsAdminSections', () => {
  it('shows them to an administrator on the admin pages', () => {
    for (const pathname of ['/admin', '/admin/users', '/admin/runs/job-1']) {
      expect.soft(showsAdminSections(pathname, admin), pathname).toBe(true);
    }
  });

  it('keeps the task list for an account without agent.admin at an admin address', () => {
    expect(showsAdminSections('/admin/users', member)).toBe(false);
    expect(showsAdminSections('/admin/users', undefined)).toBe(false);
  });

  it('keeps them off every other page', () => {
    for (const pathname of ['/', '/job-1', '/settings/my-settings', '/administrator']) {
      expect.soft(showsAdminSections(pathname, admin), pathname).toBe(false);
    }
  });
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
