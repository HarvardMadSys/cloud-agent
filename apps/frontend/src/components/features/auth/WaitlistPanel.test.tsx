// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { WaitlistPanel } from './WaitlistPanel';
import * as api from '@/lib/api/accounts';
import type { WaitlistEntry } from '@/lib/api/accounts';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';

const auth = vi.hoisted(() => ({
  state: {
    user: {
      id: 'owner',
      email: 'owner@example.test' as string | undefined,
      identity: undefined as { label: string } | undefined,
      waitlist: undefined as WaitlistEntry | undefined,
    },
  },
  refreshUser: vi.fn(),
  logout: vi.fn(),
}));
vi.mock('@/components/providers/AuthProvider', () => ({ useAuth: () => auth }));
vi.mock('@/lib/api/accounts', () => ({ getWaitlist: vi.fn(), submitApplication: vi.fn() }));
const pending: WaitlistEntry = {
  status: 'pending',
  purpose: 'Research tools',
  review_reason: null,
  version: 1,
  submitted_at: '2026-10-28T00:00:00Z',
  reviewed_at: null,
};
beforeEach(() => {
  vi.resetAllMocks();
  auth.state.user.waitlist = undefined;
  auth.state.user.email = 'owner@example.test';
  auth.state.user.identity = undefined;
  auth.refreshUser.mockResolvedValue(undefined);
});
afterEach(cleanup);
describe('waiting list access states', () => {
  it.each(['rejected', 'revoked'] as const)(
    '%s users can read a reason and explicitly reapply',
    async (status) => {
      vi.mocked(api.getWaitlist).mockResolvedValue({
        ...pending,
        status,
        review_reason: 'Please describe the project.',
      });
      vi.mocked(api.submitApplication).mockResolvedValue(pending);
      render(<WaitlistPanel />);
      await screen.findByText('Please describe the project.');
      fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Updated project' } });
      fireEvent.submit(
        screen.getByRole('button', { name: 'Submit a new application' }).closest('form')!,
      );
      await waitFor(() => expect(api.submitApplication).toHaveBeenCalledWith('Updated project'));
      expect(await screen.findByText('Waiting for review')).toBeInTheDocument();
      expect(auth.refreshUser).toHaveBeenCalled();
    },
  );
  it('pending users see their application without an Agent entry or second application form until refresh reflects approval and refreshes the current permissions', async () => {
    vi.mocked(api.getWaitlist)
      .mockResolvedValueOnce(pending)
      .mockResolvedValueOnce({ ...pending, status: 'approved' });
    render(<WaitlistPanel />);
    await screen.findByText('Waiting for review');
    expect(screen.queryByRole('link', { name: 'Open Cloud Agent' })).toBeNull();
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(screen.getByText('Research tools')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh status' }));
    expect(await screen.findByRole('link', { name: 'Open Cloud Agent' })).toHaveAttribute(
      'href',
      '/',
    );
    expect(auth.refreshUser).toHaveBeenCalled();
  });
  it('names an account without an email by the name it signs in with', async () => {
    // A login-name or phone account waiting for access.
    auth.state.user.email = undefined;
    auth.state.user.identity = { label: 'owner-lab' };
    vi.mocked(api.getWaitlist).mockResolvedValue(pending);
    render(<WaitlistPanel />);
    await screen.findByText('Waiting for review');
    expect(screen.getByText('owner-lab')).toBeInTheDocument();
  });
  it('names the application the deployment configured, in the page and its title', async () => {
    // free-agent#61: a distribution's own name, never the upstream default.
    const config = {
      ...NEUTRAL_SITE_CONFIG,
      branding: { ...NEUTRAL_SITE_CONFIG.branding, appName: 'Free Agent' },
    };
    vi.mocked(api.getWaitlist)
      .mockResolvedValueOnce({ ...pending, status: 'not_applied', purpose: '' })
      .mockResolvedValueOnce({ ...pending, status: 'approved' });
    render(
      <SiteConfigProvider config={config}>
        <WaitlistPanel />
      </SiteConfigProvider>,
    );
    expect(
      await screen.findByText(
        'Tell us how you plan to use Free Agent. An administrator will review your application.',
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { level: 1, name: 'Free Agent access' }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('How will you use Free Agent?')).toBeInTheDocument();
    expect(document.title).toBe('Free Agent access · Free Agent');
    fireEvent.click(screen.getByRole('button', { name: 'Refresh status' }));
    expect(await screen.findByRole('link', { name: 'Open Free Agent' })).toBeInTheDocument();
    expect(
      screen.getByText('You can now use Free Agent. Configure your model connection to begin.'),
    ).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent('Cloud Agent');
  });
  it('failed reads do not invent an approved or pending state', async () => {
    vi.mocked(api.getWaitlist).mockRejectedValue(new Error('temporarily unavailable'));
    render(<WaitlistPanel />);
    expect(await screen.findByRole('alert')).toHaveTextContent('temporarily unavailable');
    expect(screen.queryByRole('link', { name: 'Open Cloud Agent' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Submit application' })).toBeNull();
  });
});

it('a slow initial status read does not erase a draft or undo a submitted application', async () => {
  const initial: WaitlistEntry = {
    ...pending,
    status: 'not_applied',
    purpose: '',
    version: 0,
    submitted_at: null,
  };
  auth.state.user.waitlist = initial;
  let resolve!: (value: WaitlistEntry) => void;
  vi.mocked(api.getWaitlist).mockReturnValue(
    new Promise((done) => {
      resolve = done;
    }),
  );
  vi.mocked(api.submitApplication).mockResolvedValue(pending);
  render(<WaitlistPanel />);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'My project' } });
  fireEvent.submit(screen.getByRole('button', { name: 'Submit application' }).closest('form')!);
  await screen.findByText('Waiting for review');
  await act(async () => {
    resolve(initial);
  });
  expect(api.submitApplication).toHaveBeenCalledWith('My project');
  expect(screen.getByText('Waiting for review')).toBeInTheDocument();
});

it('a slow initial read preserves a draft before submission', async () => {
  const initial: WaitlistEntry = {
    ...pending,
    status: 'not_applied',
    purpose: '',
    version: 0,
    submitted_at: null,
  };
  auth.state.user.waitlist = initial;
  let resolve!: (value: WaitlistEntry) => void;
  vi.mocked(api.getWaitlist).mockReturnValue(
    new Promise((done) => {
      resolve = done;
    }),
  );
  render(<WaitlistPanel />);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'My draft' } });
  await act(async () => {
    resolve(initial);
  });
  expect(screen.getByRole('textbox')).toHaveValue('My draft');
});
