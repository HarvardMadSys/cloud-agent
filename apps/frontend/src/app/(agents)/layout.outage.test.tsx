// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// The real layout and session gate when the session cannot be read: an admin
// page keeps the admin sections, and the rest of the app keeps its notice.

import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { AuthProvider } from '@/components/providers/AuthProvider';
import { getSessionUser } from '@/lib/api/session';
import { APIError } from '@/lib/utils/errors';

import AgentsLayout from './layout';

const route = vi.hoisted(() => ({ pathname: '/' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => route.pathname,
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/lib/api/session', () => ({ getSessionUser: vi.fn(), endSession: vi.fn() }));
vi.mock('@/lib/api/adminSettings', () => ({ getAgentAdminSettings: vi.fn() }));

function renderAt(pathname: string) {
  route.pathname = pathname;
  render(
    <AuthProvider>
      <AgentsLayout>
        <p>page</p>
      </AgentsLayout>
    </AuthProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getSessionUser).mockRejectedValue(new APIError('NETWORK_ERROR', 'Failed to fetch'));
});
afterEach(cleanup);

it('keeps the admin sections on an admin page', async () => {
  renderAt('/admin/audit');
  expect(
    await screen.findByRole('heading', { name: 'Cannot reach the Agent service' }),
  ).toBeVisible();
  expect(screen.getByRole('link', { name: 'Audit log' })).toHaveAttribute('aria-current', 'page');
  expect(screen.queryByText(/cannot confirm your access/)).not.toBeInTheDocument();
});

it('marks the Overview at /admin, which the Admin link in the header opens', async () => {
  renderAt('/admin');
  expect(
    await screen.findByRole('heading', { name: 'Cannot reach the Agent service' }),
  ).toBeVisible();
  expect(screen.getByRole('link', { name: 'Overview' })).toHaveAttribute('aria-current', 'page');
  await waitFor(() => expect(document.title).toMatch(/^Overview · Admin/));
});

it('keeps its own notice everywhere else', async () => {
  renderAt('/task-1');
  expect(await screen.findByRole('alert')).toHaveTextContent('cannot confirm your access');
  expect(screen.getByRole('button', { name: 'Try again' })).toBeVisible();
  expect(screen.queryByRole('navigation', { name: 'Admin sections' })).not.toBeInTheDocument();
});
