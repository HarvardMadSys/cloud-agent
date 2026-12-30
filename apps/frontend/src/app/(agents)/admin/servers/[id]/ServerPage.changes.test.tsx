// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { listTime } from '@/components/features/admin/list/listTime';
import { openReview, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { getAgentRunnerHosts, type SettingPlace } from '@/lib/api/admin';
import { getSettingHistory, type SettingChange } from '@/lib/api/adminConfiguration';
import { APIError } from '@/lib/utils/errors';
import { renewalPolicy } from '@/test/compute';
import { ADA } from '@/test/settings';

import { openAbout } from '../../aboutTestFixtures';
import { SERVERS_REFRESH_MS } from '../../hosts/useServerInventory';
// Loaded on first use: here before the first test, so that no wait includes it.
import '../../settings/SettingHistory';
import { managed, resetCalls } from '../poolTestFixtures';
import { openServer } from './serverPageTestFixtures';
import { answerSettings, savesSent, settledHost } from './serverSettingsTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', async (original) => ({
  ...(await original<typeof import('@/components/providers')>()),
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/adminConfiguration', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

const at = (minute: number) => `2026-12-29T10:0${minute}:00Z`;
const BY_ADA = (minute: number) => `Ada Marsh·${listTime(at(minute))}`;
const ofTurns = { document: 'server', host: 'runner-a', key: 'slots' };
const ofLease = (key: string) => ({ document: 'lease', allocation_id: 'resource-a', key });

/** Saves of one setting, newest first, the newest at `revision`. */
function savesOf(
  place: SettingPlace,
  values: SettingChange['value'][],
  revision: number,
): SettingChange[] {
  return values.slice(0, -1).map((value, index) => ({
    ...{ host: null, allocation_id: null, secret: false, note: null, ...place },
    ...{ previous: values[index + 1], final: null, previous_cut: null },
    ...{ value, value_final: null, value_cut: null, in_use: index === 0 },
    ...{ id: 90 - index, revision: revision - index, origin: 'save', by: ADA },
    at: at(values.length - 1 - index),
  })) as SettingChange[];
}

const answerHistory = (changes: SettingChange[]) =>
  vi.mocked(getSettingHistory).mockReset().mockResolvedValue({ changes, next_before: null });
/** For which setting the history was asked, each once. */
const asked = () => [
  ...new Set(vi.mocked(getSettingHistory).mock.calls.map(([place]) => JSON.stringify(place))),
];

const control = (label: string) => screen.getByLabelText<HTMLInputElement>(label);

/** The drawer of the setting with this name, through its notes. */
async function openHistory(name: string) {
  fireEvent.click(within(openAbout(name)).getByRole('button', { name: 'History' }));
  return waitFor(() => {
    const drawer = screen.getByRole('dialog', { name });
    expect(within(drawer).queryByRole('status')).toBeNull();
    return drawer;
  });
}
const values = (drawer: HTMLElement) =>
  within(drawer)
    .queryAllByRole('listitem')
    .map((entry) => entry.textContent);

async function openTurns() {
  const servers = answerSettings({ hosts: [settledHost({ slots_desired: 6 })] });
  openServer('runner-a', 'settings');
  await screen.findByRole('region', { name: 'Capacity' });
  return servers;
}
async function openLease() {
  const policy = renewalPolicy({ enabled: true, reason: 'Evaluation', node_types: ['r6615'] });
  const allocation = managed({ management_mode: 'manage', policy_revision: 5, policy });
  const servers = answerSettings({ allocations: [allocation] });
  openServer('resource-a', 'lease');
  await screen.findByRole('region', { name: 'Renewal' });
  return servers;
}

beforeEach(() => resetCalls());
afterEach(() => {
  act(() => toast.remove());
  cleanup();
});

describe('who changed a setting of a server', () => {
  it('stands behind the (i) of its row, and of one that every server has', async () => {
    await openTurns();
    answerHistory(savesOf(ofTurns, [6, 8, null], 3));
    const about = openAbout('Turns at once');
    expect(await within(about).findByText('by Ada Marsh')).toBeVisible();
    expect(asked()).toEqual([
      JSON.stringify({ document: 'server', key: 'slots', host: 'runner-a' }),
    ]);
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });

    answerHistory([]);
    fireEvent.click(screen.getByText('Size').closest('summary, button')!);
    expect(await within(openAbout('CPU')).findByText('Never')).toBeVisible();
    expect(asked()).toEqual([
      JSON.stringify({ document: 'server', key: 'sandbox_cpu_millicores', host: 'runner-a' }),
    ]);
  });

  it('opens with every value it had, and the way to the entries of the audit log', async () => {
    await openTurns();
    answerHistory(savesOf(ofTurns, [6, 8, null], 3));
    const drawer = await openHistory('Turns at once');
    expect(values(drawer)).toEqual([
      `6In use${BY_ADA(2)}`,
      `8${BY_ADA(1)}Use again`,
      'The number from its installationBefore the first changeUse again',
    ]);
    expect(within(drawer).getByRole('link', { name: 'Open in Audit log' })).toHaveAttribute(
      'href',
      '/admin/audit?document=server&setting=slots&host=runner-a&actors=all',
    );
  });

  it('is asked of its lease by the allocation', async () => {
    await openLease();
    answerHistory(savesOf(ofLease('renew_before_seconds'), [3600, 7200, 3600], 5));
    const drawer = await openHistory('Ask before the end');
    expect(asked()).toEqual([
      JSON.stringify({
        document: 'lease',
        key: 'renew_before_seconds',
        allocation_id: 'resource-a',
      }),
    ]);
    expect(within(drawer).getByRole('link', { name: 'Open in Audit log' })).toHaveAttribute(
      'href',
      '/admin/audit?document=lease&setting=renew_before_seconds&allocation_id=resource-a&actors=all',
    );
  });
});

describe('an earlier value of a server', () => {
  it('goes into the row, and is saved like any other change', async () => {
    await openTurns();
    answerHistory(savesOf(ofTurns, [6, 8, null], 3));
    const drawer = await openHistory('Turns at once');
    fireEvent.click(within(drawer).getByRole('button', { name: 'Use again', description: '8' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(control('Turns at once')).toHaveValue('8');
    expect(control('Turns at once')).toHaveFocus();
    saveIn(await openReview());
    await waitFor(() => expect(savesSent()).toHaveLength(1));
    expect(savesSent()[0].documents).toEqual([
      { document: 'server', host: 'runner-a', reviewed_revision: 3, changes: { slots: 8 } },
    ]);
  });

  it('brings along what goes together with it', async () => {
    await openLease();
    answerHistory(savesOf(ofLease('rotation_enabled'), [false, true, false], 5));
    const drawer = await openHistory('Replace the node');
    fireEvent.click(within(drawer).getByRole('button', { name: 'Use again', description: 'On' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(control('Ask before the end')).toHaveValue('3');
  });

  it('waits until the page has the save that the history has, and says why it has not', async () => {
    const servers = await openTurns();
    answerHistory(savesOf(ofTurns, [9, 6, null], 4));
    const answered = vi.mocked(getAgentRunnerHosts).getMockImplementation()!;
    vi.mocked(getAgentRunnerHosts).mockRejectedValue(new Error('Gateway down'));
    const drawer = await openHistory('Turns at once');
    const again = () => within(drawer).getByRole('button', { name: 'Use again', description: '6' });
    expect(
      await within(drawer).findByText('Could not read the settings: Gateway down'),
    ).toBeVisible();
    expect(again()).toHaveAttribute('aria-disabled', 'true');

    servers.hosts = [settledHost({ slots_desired: 9, settings_revision: 4 })];
    vi.mocked(getAgentRunnerHosts).mockImplementation(async () => ({
      ...(await answered()),
      hosts: servers.hosts,
    }));
    fireEvent.click(within(drawer).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(again()).toHaveAttribute('aria-disabled', 'false'));
    expect(within(drawer).queryByText(/^Could not read the settings/)).toBeNull();
    expect(document.getElementById('setting-slots')).toHaveValue('9');

    // A later save, for which the page is only being read.
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    vi.mocked(getAgentRunnerHosts).mockReturnValue(new Promise(() => {}));
    answerHistory(savesOf(ofTurns, [10, 9, 6, null], 5));
    const later = await openHistory('Turns at once');
    await within(later).findByText('10');
    expect(within(later).queryByText(/^Could not read the settings/)).toBeNull();
  });

  it('is read again after a save of the lease, whose earlier node was saved more often', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    onTestFinished(() => void vi.useRealTimers());
    const { allocations } = await openLease();
    const onEarlierNode = { ...ofLease('renew_before_seconds'), allocation_id: 'resource-old' };
    const before = savesOf(onEarlierNode, [7200, 3600], 12);
    answerHistory(before);
    const drawer = await openHistory('Ask before the end');
    await within(drawer).findByText('In use');
    const [lease] = allocations;
    const policy = { ...lease.policy!, renew_before_seconds: 14_400 };
    answerSettings({ allocations: [{ ...lease, policy, policy_revision: 6 }] });
    const [now] = savesOf(ofLease('renew_before_seconds'), [14_400, 7200], 6);
    answerHistory([now, { ...before[0], in_use: false }]);
    await act(() => vi.advanceTimersByTimeAsync(SERVERS_REFRESH_MS));
    await waitFor(() => expect(values(drawer)[0]).toMatch(/^4 hoursIn use/));
  });

  it.each([
    ['to the history', getSettingHistory],
    ['to the server, once the history has a newer value', getAgentRunnerHosts],
  ])('closes the page where access is refused %s', async (_what, read) => {
    await openTurns();
    answerHistory(savesOf(ofTurns, [9, 6, null], 4));
    vi.mocked(read)
      .mockReset()
      .mockRejectedValue(new APIError('refused', 'No.', 403));
    fireEvent.click(within(openAbout('Turns at once')).getByRole('button', { name: 'History' }));
    expect(await screen.findByText('Your access to the servers was revoked.')).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Capacity' })).toBeNull();
  });
});
