// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Change } from '@/components/features/admin/values/types';
import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { chooseOption } from '@/components/ui/__tests__/select';
import type { AccountEntry } from '@/lib/api/accounts';
import { getConfiguration, saveConfiguration } from '@/lib/api/adminConfiguration';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { configurationOf, settingsServer } from '@/test/settings';

import { Application } from '../users/AccountFacts';
import { catalogueOf } from './catalogue';
import { domainsRefused, listedDomains, onDomainList } from './domainEntries';
import { SettingsPages } from './SettingsPages';

vi.mock('next/navigation', async () => (await import('@/test/windowNavigation')).windowNavigation);
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-a',
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  saveConfiguration: vi.fn(),
  getRecentSaves: vi.fn(async () => ({ changes: [], next_before: null })),
  getSettingHistory: vi.fn(async () => ({ changes: [], next_before: null })),
}));
const elsewhere = vi.hoisted(() => async () => {
  throw new Error('not part of this test');
});
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeServers: elsewhere,
  getComputeConnections: elsewhere,
  getComputeProviders: elsewhere,
  getComputeSetups: elsewhere,
  getCloudLabAutoscaling: elsewhere,
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: elsewhere,
}));

const SIGNUP_DOMAINS = 'accounts.signup_domains';
const EMPTY = 'The list is empty, so everyone who signs up gets access at once.';
const refusal = (entry: string) =>
  `“${entry}” is not a domain. Enter a domain such as example.edu or *.example.edu.`;

describe('an entry of the list', () => {
  const NO_SERVERS = { names: new Map(), available: null };
  const catalogue = catalogueOf(settingsServer().read(), NO_SERVERS);
  const said = (...to: string[]) => {
    const change = { document: 'application', key: SIGNUP_DOMAINS, from: [], to };
    return Object.values(domainsRefused([change as unknown as Change], catalogue))[0] ?? null;
  };

  // As `domain_entry` of the control plane decides (`domain/signup_domains.py`).
  it.each([
    'lab.edu',
    '*.lab.edu',
    'Lab.EDU',
    'lab.edu.',
    'a-b.c1.edu',
    '1.2',
    'xn--bcher-kva.de',
    // The server decides, since it knows the `xn--` form.
    'bücher.de',
    `${`${'a'.repeat(63)}.`.repeat(3)}${'b'.repeat(61)}`,
  ])('is a domain or its subdomains: %s', (entry) => {
    expect(said('first.edu', entry)).toBeNull();
  });

  it.each([
    '@lab.edu',
    'ada@lab.edu',
    'lab',
    '*',
    '*.',
    '*.edu',
    '*lab.edu',
    '*.*.lab.edu',
    '.lab.edu',
    'lab..edu',
    '-lab.edu',
    'lab-.edu',
    'https://lab.edu',
    'lab.edu/x',
  ])('is refused by name: %s', (entry) => {
    expect(said('first.edu', entry, 'x@y')).toBe(refusal(entry));
  });

  it('is cut in the refusal where it is long', () => {
    expect(said('x'.repeat(300))).toBe(refusal(`${'x'.repeat(80)}…`));
    expect(said(`${'a.'.repeat(130)}edu`)).toMatch(/ is not a domain\./);
  });

  it('is nothing to other settings, or to a list that goes back to its default', () => {
    const at = (key: string, to: unknown) =>
      domainsRefused(
        [{ document: 'application', key, from: '', to } as unknown as Change],
        catalogue,
      );
    expect(at('accounts.admin_emails', ['@'])).toEqual({});
    expect(at(SIGNUP_DOMAINS, null)).toEqual({});
  });
});

describe('the saved list', () => {
  it('is read from the configuration, whose list it is', () => {
    const saved = { [`application/${SIGNUP_DOMAINS}`]: { value: 'lab.edu, *.lab.edu' } };
    expect(listedDomains(configurationOf(saved))).toEqual(['lab.edu', '*.lab.edu']);
    expect(listedDomains(configurationOf())).toEqual([]);
  });

  it('has a domain itself, or under a wildcard only the ones below', () => {
    expect(onDomainList('lab.edu', ['lab.edu'])).toBe(true);
    expect(onDomainList('cs.lab.edu', ['lab.edu'])).toBe(false);
    expect(onDomainList('cs.lab.edu', ['*.lab.edu'])).toBe(true);
    expect(onDomainList('lab.edu', ['*.lab.edu'])).toBe(false);
    expect(onDomainList('badlab.edu', ['*.lab.edu'])).toBe(false);
  });

  it('has an international domain in either of its forms', () => {
    const ascii = 'xn--bcher-kva.de';
    expect(onDomainList('bücher.de', [ascii])).toBe(true);
    expect(onDomainList('Bücher.de', ['bücher.de'])).toBe(true);
    expect(onDomainList(ascii, ['bücher.de'])).toBe(true);
    expect(onDomainList('cs.bücher.de', [`*.${ascii}`])).toBe(true);
    expect(onDomainList('bücher.de', [`*.${ascii}`, 'bucher.de'])).toBe(false);
  });
});

describe('an application from an address', () => {
  const applicant = {
    id: 'ada',
    email: 'ada@bücher.de',
    status: 'active',
    waitlist: { status: 'pending', purpose: 'Thesis', submitted_at: null },
    created_at: '2026-12-01T12:00:00Z',
  } as unknown as AccountEntry;
  const show = () => render(<Application account={applicant} onDenied={() => {}} />);

  it('says whether its domain is on the list, and nothing of a list that is not read again', async () => {
    appQueryClient.clear();
    const saved = { [`application/${SIGNUP_DOMAINS}`]: { value: 'xn--bcher-kva.de' } };
    vi.mocked(getConfiguration).mockResolvedValue(configurationOf(saved));
    show();
    expect(await screen.findByText('on the domain list')).toBeInTheDocument();
    cleanup();

    vi.mocked(getConfiguration).mockRejectedValue(new Error('unreachable'));
    show();
    await waitFor(() => expect(screen.queryByText(/on the domain list/)).toBeNull());
    expect(screen.getByText('bücher.de')).toBeInTheDocument();
  });
});

describe('the list on its page', () => {
  const list = () => screen.queryByRole('list', { name: 'Domains that need no approval' });
  const box = () => screen.getByRole('textbox', { name: 'Domains that need no approval' });
  const entries = () =>
    within(list()!)
      .queryAllByRole('listitem')
      .map((entry) => entry.querySelector('[title]')!.getAttribute('title'));
  const add = (text: string) => {
    fireEvent.change(box(), { target: { value: text } });
    fireEvent.keyDown(box(), { key: 'Enter' });
  };

  async function open(states: Parameters<typeof settingsServer>[0]) {
    const server = settingsServer(states);
    vi.mocked(getConfiguration).mockImplementation(async () => server.read());
    vi.mocked(saveConfiguration).mockImplementation(async (change) => server.save(change));
    window.history.replaceState(null, '', '/admin/settings/sign-in');
    render(<SettingsPages />);
    await screen.findByRole('combobox', { name: 'Approval' });
    await act(async () => {});
  }
  const sent = () => vi.mocked(saveConfiguration).mock.calls.at(-1)![0].documents[0].changes;

  beforeEach(() => {
    appQueryClient.clear();
    vi.mocked(saveConfiguration).mockReset();
  });
  afterEach(cleanup);

  it('shows with the policy that reads it, says what an empty one does, and saves with it', async () => {
    await open({});
    expect(list()).toBeNull();
    chooseOption(screen.getByRole('combobox', { name: 'Approval' }), 'Listed domains need none');
    expect(box()).toHaveAccessibleDescription(EMPTY);

    fireEvent.paste(box(), {
      clipboardData: { getData: () => 'lab.edu, *.lab.edu\nother.edu;lab.edu' },
    });
    expect(entries()).toEqual(['lab.edu', '*.lab.edu', 'other.edu']);
    expect(screen.queryByText(EMPTY)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove other.edu' }));

    const review = await openReview();
    expect(review).toHaveTextContent('People at the listed domains get access at once.');
    saveIn(review);
    await waitFor(() =>
      expect(sent()).toEqual({
        'accounts.approval_policy': 'domains',
        [SIGNUP_DOMAINS]: 'lab.edu,*.lab.edu',
      }),
    );
  });

  it('says at the list which entry is no domain, and saves once it is gone', async () => {
    await open({
      'application/accounts.approval_policy': { value: 'domains' },
      [`application/${SIGNUP_DOMAINS}`]: { value: 'a.edu, b.edu' },
    });
    expect(entries()).toEqual(['a.edu', 'b.edu']);
    add('@lab.edu');
    expect(screen.getByRole('alert')).toHaveTextContent(refusal('@lab.edu'));
    expect(box()).toBeInvalid();
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
    expect(saveConfiguration).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Remove @lab.edu' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    add('*.lab.edu');
    saveIn(await openReview());
    await waitFor(() => expect(sent()).toEqual({ [SIGNUP_DOMAINS]: 'a.edu,b.edu,*.lab.edu' }));
  });

  /** One change in the review. */
  const reviewed = (label: string) =>
    within(screen.getByRole('dialog')).getByRole('heading', { name: label }).closest('li')!;
  const APPROVAL = 'Approval';
  const DOMAINS = 'Domains that need no approval';

  it('warns at the policy that starts to read an empty list, and no more once it has a domain', async () => {
    await open({});
    chooseOption(screen.getByRole('combobox', { name: APPROVAL }), 'Listed domains need none');
    fireEvent.click(within(await openReview()).getByRole('button', { name: 'Cancel' }));
    await openReview();
    expect(reviewed(APPROVAL)).toHaveTextContent(EMPTY);
    fireEvent.click(screen.getByRole('button', { name: 'Close review' }));

    add('lab.edu');
    const review = await openReview();
    expect(review).toHaveAccessibleName('Review 2 changes');
    expect(review).not.toHaveTextContent(EMPTY);
    // Without the domain it is as before.
    fireEvent.click(within(review).getByRole('button', { name: `Leave out ${DOMAINS}` }));
    expect(reviewed(APPROVAL)).toHaveTextContent(EMPTY);
    saveIn(review);
    await waitFor(() => expect(sent()).toEqual({ 'accounts.approval_policy': 'domains' }));
  });

  it.each([
    ['', 'Remove a.edu'],
    [null, 'Use default'],
  ])('warns in the review of a save that empties it with %j', async (value, button) => {
    await open({
      'application/accounts.approval_policy': { value: 'domains' },
      [`application/${SIGNUP_DOMAINS}`]: { value: 'a.edu' },
    });
    if (value === null) fireEvent.click(screen.getByRole('button', { name: `About ${DOMAINS}` }));
    fireEvent.click(await screen.findByRole('button', { name: button }));
    const review = await openReview();
    expect(within(review).getAllByText(EMPTY)).toHaveLength(1);
    saveIn(review);
    await waitFor(() => expect(sent()).toEqual({ [SIGNUP_DOMAINS]: value }));
  });

  it('does not warn while an administrator approves', async () => {
    await open({
      'application/accounts.approval_policy': { value: 'domains' },
      [`application/${SIGNUP_DOMAINS}`]: { value: 'a.edu' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Remove a.edu' }));
    chooseOption(screen.getByRole('combobox', { name: APPROVAL }), 'An administrator approves');
    expect(await openReview()).not.toHaveTextContent(EMPTY);
  });
});
