// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AdminNavigation, adminSectionAt } from './AdminNavigation';

// The setup notice above the sections reads the settings; it has its own tests.
const settings = vi.hoisted(() => vi.fn(() => new Promise(() => {})));
vi.mock('@/lib/api/adminSettings', () => ({ getAgentAdminSettings: settings }));
// So does the queue notice, with the queue's state.
const queue = vi.hoisted(() => vi.fn(() => new Promise(() => {})));
vi.mock('@/lib/api/queueStatus', () => ({ getAdminQueueStatus: queue }));

afterEach(cleanup);

describe('AdminNavigation', () => {
  it('names the section in the title, and an address that matches no page as not found', async () => {
    const { unmount } = render(<AdminNavigation current="servers" />);
    await waitFor(() => expect(document.title).toMatch(/^Servers · Admin/));
    unmount();
    render(<AdminNavigation current="notFound" />);
    await waitFor(() => expect(document.title).toMatch(/^Page not found · Admin/));
  });

  it('lists no sections itself: the sidebar does', () => {
    render(<AdminNavigation current="users" />);
    expect(screen.queryByRole('navigation', { name: 'Admin sections' })).not.toBeInTheDocument();
  });

  it('reads no settings when asked to show no setup notice', () => {
    settings.mockClear();
    render(<AdminNavigation current="users" setupNotice={false} />);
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

  it.each([
    ['/admin/', 'overview'],
    ['/admin/usage/', 'usage'],
  ])('reads %s with its trailing slash as %s', (pathname, key) => {
    expect(adminSectionAt(pathname)?.key).toBe(key);
  });

  it.each(['/admin/overview', '/admin/no-such-page'])('finds none at %s', (pathname) => {
    expect(adminSectionAt(pathname)).toBeNull();
  });
});
