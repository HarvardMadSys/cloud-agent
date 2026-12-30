// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ResizablePane } from '@/components/features/agents/useResizablePane';
import { AdminSidebar } from './AdminSidebar';

const location = vi.hoisted(() => ({ pathname: '/admin/usage' }));
vi.mock('next/navigation', () => ({ usePathname: () => location.pathname }));
vi.mock('@/components/features/agents/sidebar/AccountMenu', () => ({
  AccountMenu: () => <div data-testid="account-menu" />,
}));
vi.mock('@/components/features/agents/PaneResizer', () => ({ PaneResizer: () => null }));

const pane = { width: 280 } as ResizablePane;

afterEach(cleanup);

describe('AdminSidebar', () => {
  it('lists the admin sections with the one at the address marked, and a way back to tasks', () => {
    render(<AdminSidebar collapsed={false} pane={pane} backHref="/job-1" />);
    const nav = screen.getByRole('navigation', { name: 'Admin sections' });
    expect(within(nav).getAllByRole('link')).toHaveLength(13);
    expect(within(nav).getByRole('link', { name: 'Usage' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.getByRole('link', { name: 'Back to tasks' })).toHaveAttribute('href', '/job-1');
    expect(screen.getByTestId('account-menu')).toBeInTheDocument();
  });

  it('names its three groups, in English, and opens the Overview at /admin', () => {
    location.pathname = '/admin';
    render(<AdminSidebar collapsed={false} pane={pane} backHref="/" />);
    const nav = screen.getByRole('navigation', { name: 'Admin sections' });
    expect(nav).toHaveAttribute('lang', 'en');
    const names = (group: string) =>
      within(within(nav).getByRole('group', { name: group }))
        .getAllByRole('link')
        .map((link) => link.textContent);
    expect(names('Infrastructure')).toEqual(['Servers', 'Sandboxes', 'Agents', 'Models']);
    expect(names('Monitoring')).toEqual(['Activity', 'Usage', 'Measurements']);
    expect(names('Administration')).toEqual(['Security', 'Audit log', 'Database']);
    expect(within(nav).getAllByRole('group')).toHaveLength(3);
    const links = within(nav).getAllByRole('link');
    expect(links.slice(0, 3).map((link) => link.textContent)).toEqual([
      'Overview',
      'Users',
      'Settings',
    ]);
    const overview = within(nav).getByRole('link', { name: 'Overview' });
    expect(overview).toHaveAttribute('href', '/admin');
    expect(overview).toHaveAttribute('aria-current', 'page');
  });

  it('marks Activity on a session page and nothing at an address that matches no page', () => {
    location.pathname = '/admin/conversations/thread_1';
    const view = render(<AdminSidebar collapsed={false} pane={pane} backHref="/" />);
    expect(screen.getByRole('link', { name: 'Activity' })).toHaveAttribute('aria-current', 'page');
    location.pathname = '/admin/no-such-page';
    view.rerender(<AdminSidebar collapsed={false} pane={pane} backHref="/" />);
    for (const link of within(screen.getByRole('navigation')).getAllByRole('link')) {
      expect(link).not.toHaveAttribute('aria-current');
    }
  });

  it('shows nothing while folded', () => {
    const { container } = render(<AdminSidebar collapsed pane={pane} backHref="/" />);
    expect(container).toBeEmptyDOMElement();
  });
});
