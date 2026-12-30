// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { getConfiguration, saveConfiguration } from '@/lib/api/adminConfiguration';
import { settingsServer } from '@/test/settings';

import { ConfigurationSetup } from './ConfigurationSetup';
import { otherWebOrigin, webAppUrlWarning } from './webAppUrl';

vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  saveConfiguration: vi.fn(),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: () => Promise.reject(new Error('not part of this test')),
}));

const ALIAS = 'https://agent.example.org';

afterEach(cleanup);

describe('the web address compared with the address the console is open at', () => {
  it('finds another origin than the one served, and none in a blank or unreadable value', () => {
    for (const [value, served, other] of [
      ['https://agent.example.org/', 'https://agent.example.org', null],
      ['https://agent.example.org/app', 'http://agent.example.org', 'https://agent.example.org'],
      [
        'https://agent.example.org:8443',
        'https://agent.example.org',
        'https://agent.example.org:8443',
      ],
      ['  https://other.example.org  ', 'https://agent.example.org', 'https://other.example.org'],
      ['', 'https://agent.example.org', null],
      ['not a url', 'https://agent.example.org', null],
      [null, 'https://agent.example.org', null],
    ] as const) {
      expect.soft(otherWebOrigin(value, served), `${value} at ${served}`).toBe(other);
    }
  });

  it('says why a mismatch matters, and says nothing when they match', () => {
    const served = window.location.origin;
    expect(webAppUrlWarning(`${served}/`)).toBeNull();
    expect(webAppUrlWarning(ALIAS)).toBe(
      `This console is open at ${served}, but the web address is ${ALIAS}. Sign-in callbacks ` +
        `and links in emails are built from the web address. If ${ALIAS} is not another address ` +
        'of this app, change it.',
    );
  });

  it('warns at the setting and in the review, without refusing it', async () => {
    const served = window.location.origin;
    const server = settingsServer({ 'application/web_base_url': { value: ALIAS } });
    vi.mocked(getConfiguration).mockImplementation(async () => server.read());
    vi.mocked(saveConfiguration).mockImplementation(async (change) => server.save(change));
    render(<ConfigurationSetup recoveryToken="recovery" onDenied={vi.fn()} />);
    const field = await screen.findByLabelText('Web address');
    expect(screen.getByText(/^This console is open at/)).toHaveTextContent(
      `but the web address is ${ALIAS}.`,
    );
    fireEvent.change(field, { target: { value: served } });
    expect(screen.queryByText(/^This console is open at/)).not.toBeInTheDocument();

    fireEvent.change(field, { target: { value: 'https://alias.example.org' } });
    expect(field).toHaveAccessibleDescription(
      expect.stringContaining('but the web address is https://alias.example.org.'),
    );
    const review = await openReview();
    expect(review).toHaveTextContent('Sign-in callbacks and links in emails are built from');
    saveIn(review);
    await waitFor(() =>
      expect(vi.mocked(saveConfiguration).mock.calls[0][0].documents[0].changes).toEqual({
        web_base_url: 'https://alias.example.org',
      }),
    );
  });
});
