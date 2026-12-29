// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { AdminSectionLinks } from './AdminSectionLinks';

const labels = (element: HTMLElement) =>
  within(element)
    .getAllByRole('link')
    .map((link) => link.textContent);

afterEach(cleanup);

describe('AdminSectionLinks', () => {
  it('lists the Overview and the users, then three named groups with Settings last', () => {
    render(<AdminSectionLinks current="settings" />);
    const nav = screen.getByRole('navigation', { name: 'Admin sections' });
    expect(nav).toHaveAttribute('lang', 'en');
    expect(labels(nav)).toEqual([
      'Overview',
      'Users',
      'Servers',
      'Sandboxes',
      'Agents',
      'Models',
      'Activity',
      'Usage',
      'Measurements',
      'Security',
      'Audit log',
      'Database',
      'Settings',
    ]);
    expect(labels(within(nav).getByRole('group', { name: 'Infrastructure' }))).toEqual([
      'Servers',
      'Sandboxes',
      'Agents',
      'Models',
    ]);
    expect(labels(within(nav).getByRole('group', { name: 'Monitoring' }))).toEqual([
      'Activity',
      'Usage',
      'Measurements',
    ]);
    expect(labels(within(nav).getByRole('group', { name: 'Administration' }))).toEqual([
      'Security',
      'Audit log',
      'Database',
      'Settings',
    ]);
    expect(within(nav).getAllByRole('group')).toHaveLength(3);
    expect(within(nav).getByRole('link', { name: 'Settings' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('keeps the Servers section at its address and marks it on a server page', () => {
    render(<AdminSectionLinks current="servers" />);
    const servers = screen.getByRole('link', { name: 'Servers' });
    expect(servers).toHaveAttribute('href', '/admin/servers');
    expect(servers).toHaveAttribute('aria-current', 'page');
  });

  it('marks no link when no section is current', () => {
    render(<AdminSectionLinks current={null} />);
    for (const link of screen.getAllByRole('link')) {
      expect(link).not.toHaveAttribute('aria-current');
    }
  });
});
