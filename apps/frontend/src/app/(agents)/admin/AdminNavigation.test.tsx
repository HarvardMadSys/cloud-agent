// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AdminNavigation } from './AdminNavigation';

// The setup notice above the sections reads the settings; it has its own tests.
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: () => new Promise(() => {}),
}));

const labels = (element: HTMLElement) =>
  within(element)
    .getAllByRole('link')
    .map((link) => link.textContent);

afterEach(cleanup);

describe('AdminNavigation', () => {
  it('lists what an administrator governs first, then named groups, and Settings last', () => {
    render(<AdminNavigation current="settings" />);
    const nav = screen.getByRole('navigation', { name: 'Admin sections' });
    expect(labels(nav)).toEqual([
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
    expect(links).toHaveLength(9);
    for (const link of links) expect(link).not.toHaveAttribute('aria-current');
    await waitFor(() => expect(document.title).toMatch(/^Page not found · Admin/));
  });
});
