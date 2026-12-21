// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AdminNavigation, adminSectionAt } from './AdminNavigation';

// The setup notice above the sections reads the settings; it has its own tests.
const settings = vi.hoisted(() => vi.fn(() => new Promise(() => {})));
vi.mock('@/lib/api/adminSettings', () => ({ getAgentAdminSettings: settings }));
// So does the queue notice, with the queue's state.
const queue = vi.hoisted(() => vi.fn(() => new Promise(() => {})));
vi.mock('@/lib/api/queueStatus', () => ({ getAdminQueueStatus: queue }));

const labels = (element: HTMLElement) =>
  within(element)
    .getAllByRole('link')
    .map((link) => link.textContent);

afterEach(cleanup);

describe('AdminNavigation', () => {
  it('lists the Overview, then what an administrator governs, named groups, and Settings last', () => {
    render(<AdminNavigation current="settings" />);
    const nav = screen.getByRole('navigation', { name: 'Admin sections' });
    expect(labels(nav)).toEqual([
      'Overview',
      'Users',
      'Usage',
      'Audit log',
      'Servers',
      'Sandboxes',
      'Activity',
      'Measurements',
      'Database',
      'Settings',
    ]);
    expect(labels(within(nav).getByRole('group', { name: 'Infrastructure' }))).toEqual([
      'Servers',
      'Sandboxes',
    ]);
    expect(labels(within(nav).getByRole('group', { name: 'Diagnostics' }))).toEqual([
      'Activity',
      'Measurements',
      'Database',
    ]);
    expect(within(nav).getAllByRole('group')).toHaveLength(2);
    expect(within(nav).getByRole('link', { name: 'Settings' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('opens the Overview at /admin and marks it there', async () => {
    render(<AdminNavigation current="overview" />);
    const overview = screen.getByRole('link', { name: 'Overview' });
    expect(overview).toHaveAttribute('href', '/admin');
    expect(overview).toHaveAttribute('aria-current', 'page');
    await waitFor(() => expect(document.title).toMatch(/^Overview · Admin/));
  });

  it('keeps the Servers section at its address and marks it on a server page', () => {
    render(<AdminNavigation current="servers" />);
    const servers = screen.getByRole('link', { name: 'Servers' });
    expect(servers).toHaveAttribute('href', '/admin/hosts');
    expect(servers).toHaveAttribute('aria-current', 'page');
  });

  it('marks no section at an admin address that matches no page, and says so in the title', async () => {
    render(<AdminNavigation current="notFound" />);
    const links = within(screen.getByRole('navigation', { name: 'Admin sections' })).getAllByRole(
      'link',
    );
    expect(links).toHaveLength(10);
    for (const link of links) expect(link).not.toHaveAttribute('aria-current');
    await waitFor(() => expect(document.title).toMatch(/^Page not found · Admin/));
  });

  it('reads no settings when asked to show no setup notice', () => {
    settings.mockClear();
    render(<AdminNavigation current="users" setupNotice={false} />);
    expect(screen.getByRole('link', { name: 'Users' })).toHaveAttribute('aria-current', 'page');
    expect(settings).not.toHaveBeenCalled();
  });

  it('reads the queue unless asked to show no queue notice', () => {
    queue.mockClear();
    const { unmount } = render(<AdminNavigation current="users" />);
    expect(queue).toHaveBeenCalledTimes(1);
    unmount();
    queue.mockClear();
    render(<AdminNavigation current="users" queueNotice={false} />);
    expect(queue).not.toHaveBeenCalled();
  });
});

describe('adminSectionAt', () => {
  it.each([
    ['/admin', 'overview', 'Overview'],
    ['/admin/users/teams/team_1', 'users', 'Users'],
    ['/admin/hosts', 'servers', 'Servers'],
    ['/admin/servers', 'servers', 'Servers'],
    ['/admin/conversations/thread_1', 'activity', 'Activity'],
    ['/admin/runs/job_1', 'activity', 'Activity'],
    ['/admin/settings/github-app', 'settings', 'Settings'],
  ])('finds the section that marks %s', (pathname, key, label) => {
    expect(adminSectionAt(pathname)).toEqual({ key, label });
  });

  it.each(['/admin/overview', '/admin/', '/admin/no-such-page'])('finds none at %s', (pathname) => {
    expect(adminSectionAt(pathname)).toBeNull();
  });
});
