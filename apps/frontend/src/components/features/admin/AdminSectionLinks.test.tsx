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
  it('lists the Overview, then what an administrator governs, named groups, and Settings last', () => {
    render(<AdminSectionLinks current="settings" layout="list" />);
    const nav = screen.getByRole('navigation', { name: 'Admin sections' });
    expect(nav).toHaveAttribute('lang', 'en');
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

  it('keeps the Servers section at its address and marks it on a server page', () => {
    render(<AdminSectionLinks current="servers" layout="row" />);
    const servers = screen.getByRole('link', { name: 'Servers' });
    expect(servers).toHaveAttribute('href', '/admin/hosts');
    expect(servers).toHaveAttribute('aria-current', 'page');
  });

  it('opens the Overview at /admin and marks it there', () => {
    render(<AdminSectionLinks current="overview" layout="list" />);
    const overview = screen.getByRole('link', { name: 'Overview' });
    expect(overview).toHaveAttribute('href', '/admin');
    expect(overview).toHaveAttribute('aria-current', 'page');
  });

  it('marks a turn page as Activity, and none when no section is current', () => {
    const { rerender } = render(<AdminSectionLinks current="runs" layout="list" />);
    expect(screen.getByRole('link', { name: 'Activity' })).toHaveAttribute('aria-current', 'page');
    rerender(<AdminSectionLinks current={null} layout="list" />);
    for (const link of screen.getAllByRole('link')) {
      expect(link).not.toHaveAttribute('aria-current');
    }
  });
});
