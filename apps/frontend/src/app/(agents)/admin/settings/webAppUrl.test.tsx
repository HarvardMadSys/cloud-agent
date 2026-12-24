// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentAdminSettings, setAgentAdminSettings } from '@/lib/api/adminSettings';

import ApplicationSettings from './ApplicationSettings';
import { otherWebOrigin, webAppUrlWarning } from './webAppUrl';
import { expectReady } from '@/test/heldRequest';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));

const ALIAS = 'https://agent.example.org';

beforeEach(() => {
  vi.mocked(getAgentAdminSettings).mockResolvedValue({
    revision: 1,
    definitions: [
      {
        key: 'web_base_url',
        label: 'Web app URL',
        description: 'The address people open the app at.',
        category: 'Sign-in',
        kind: 'string',
        default: '',
        secret: false,
      },
    ],
    values: { web_base_url: ALIAS },
    secret_configured: {},
  });
});
afterEach(cleanup);

describe('the Web app URL compared with the address the console is open at', () => {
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
      `This console is open at ${served}, but the Web app URL is ${ALIAS}. Sign-in callbacks ` +
        `and links in emails are built from the Web app URL. If ${ALIAS} is not another address ` +
        'of this app, change it.',
    );
  });

  it('warns beside the saved value, while editing, and in the review, without refusing it', async () => {
    const served = window.location.origin;
    render(<ApplicationSettings />);

    const shown = await screen.findByLabelText('Web app URL');
    expect(screen.getByText(/^This console is open at/)).toHaveTextContent(
      `but the Web app URL is ${ALIAS}.`,
    );
    fireEvent.click(
      within(shown.closest('form')!.parentElement!).getByRole('button', { name: /^Edit / }),
    );

    const field = screen.getByLabelText('Web app URL');
    fireEvent.change(field, { target: { value: served } });
    expect(screen.queryByText(/^This console is open at/)).not.toBeInTheDocument();

    fireEvent.change(field, { target: { value: 'https://alias.example.org' } });
    expect(field).toHaveAccessibleDescription(
      expect.stringContaining('but the Web app URL is https://alias.example.org.'),
    );
    fireEvent.click(screen.getByRole('button', { name: /^Review .* changes$/ }));
    const review = screen.getByRole('dialog', { name: 'Review changes' });
    expect(review).toHaveTextContent('Sign-in callbacks and links in emails are built from');
    expectReady(within(review).getByRole('button', { name: 'Apply changes' }));
    fireEvent.click(within(review).getByRole('button', { name: 'Apply changes' }));
    expect(vi.mocked(setAgentAdminSettings).mock.calls[0].slice(0, 2)).toEqual([
      { web_base_url: 'https://alias.example.org' },
      1,
    ]);
  });
});
