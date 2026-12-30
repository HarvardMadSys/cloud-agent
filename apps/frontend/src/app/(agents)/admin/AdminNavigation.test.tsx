// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { adminSectionAt } from '@/components/features/admin/adminSections';
import { AdminNavigation } from './AdminNavigation';

const settings = vi.hoisted(() => vi.fn((): Promise<unknown> => new Promise(() => {})));
vi.mock('@/lib/api/adminConfiguration', () => ({ getConfiguration: settings }));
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

  it('says on every page, Settings too, that something has to be set up', async () => {
    settings.mockResolvedValueOnce({
      setup: { required: true, groups: [], bootstrap_missing: [] },
    });
    render(<AdminNavigation current="settings" />);
    expect(await screen.findByText('Administrator setup required.')).toBeVisible();
  });

  it('reads the queue', () => {
    queue.mockClear();
    render(<AdminNavigation current="users" />);
    expect(queue).toHaveBeenCalledTimes(1);
  });

  it('leaves both notices to the Overview, which has a line for each', () => {
    queue.mockClear();
    settings.mockClear();
    render(<AdminNavigation current="overview" />);
    expect(queue).not.toHaveBeenCalled();
    expect(settings).not.toHaveBeenCalled();
  });
});

describe('adminSectionAt', () => {
  it('finds the section that marks a page below it', () => {
    for (const [pathname, key, label] of [
      ['/admin', 'overview', 'Overview'],
      ['/admin/users/teams/team_1', 'users', 'Users'],
      ['/admin/servers', 'servers', 'Servers'],
      ['/admin/servers', 'servers', 'Servers'],
      ['/admin/conversations/thread_1', 'activity', 'Activity'],
      ['/admin/runs/job_1', 'activity', 'Activity'],
      ['/admin/settings/github-app', 'settings', 'Settings'],
    ]) {
      expect.soft(adminSectionAt(pathname), pathname).toEqual({ key, label });
    }
  });

  it('reads an address with its trailing slash', () => {
    for (const [pathname, key] of [
      ['/admin/', 'overview'],
      ['/admin/usage/', 'usage'],
    ]) {
      expect.soft(adminSectionAt(pathname)?.key, pathname).toBe(key);
    }
  });

  it('finds none at an address no section has', () => {
    for (const pathname of ['/admin/overview', '/admin/no-such-page']) {
      expect.soft(adminSectionAt(pathname), pathname).toBeNull();
    }
  });
});
