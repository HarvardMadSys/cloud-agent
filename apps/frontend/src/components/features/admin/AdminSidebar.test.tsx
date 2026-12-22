// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ResizablePane } from '@/components/features/agents/useResizablePane';
import { AdminSidebar } from './AdminSidebar';

const location = vi.hoisted(() => ({ pathname: '/admin/usage' }));
vi.mock('next/navigation', () => ({ usePathname: () => location.pathname }));
// The account menu reads the session; it has its own tests.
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
    expect(within(nav).getAllByRole('link')).toHaveLength(10);
    expect(within(nav).getByRole('link', { name: 'Usage' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.getByRole('link', { name: 'Back to tasks' })).toHaveAttribute('href', '/job-1');
    expect(screen.getByTestId('account-menu')).toBeInTheDocument();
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
