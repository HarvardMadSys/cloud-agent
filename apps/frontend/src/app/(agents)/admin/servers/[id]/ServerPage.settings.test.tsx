// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { chooseOption } from '@/components/ui/__tests__/select';
import * as api from '@/lib/api/adminConfiguration';
import { APIError } from '@/lib/utils/errors';
import { nodeAddress } from '@/test/compute';
import { deferred } from '@/test/deferred';
import { ADA, configurationOf } from '@/test/settings';

import { POOL_REFRESH_MS } from '../../hosts/useRunnerPool';
import { managed, mocked, pool, resetCalls } from '../poolTestFixtures';
import { chooseAction, openServer, serverShown } from './serverPageTestFixtures';
import { settingsOf } from './serverSettings';
import { answerSettings, savesSent, settledHost, USED } from './serverSettingsTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', async (original) => ({
  ...(await original<typeof import('@/components/providers')>()),
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/adminConfiguration', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });
vi.mock('./serverSettings', { spy: true });

const section = (name: string) => screen.queryByRole('region', { name });
/** The control of a setting, in the fold it is in or out of it. */
const control = (label: string) => screen.getByLabelText<HTMLInputElement>(label);
const row = (label: string) => control(label).closest<HTMLElement>('[data-setting]')!;
const type = (label: string, value: string) =>
  fireEvent.change(control(label), { target: { value } });
const unfold = (name: RegExp) =>
  fireEvent.click(screen.getByText(name).closest('summary, button')!);

async function openSettings(id = 'runner-a') {
  const page = openServer(id, 'settings');
  await screen.findByRole('region', { name: 'Capacity' });
  return page;
}

async function saveAll(note?: string) {
  const review = await openReview();
  if (note) fireEvent.change(within(review).getByLabelText(/Note/), { target: { value: note } });
  saveIn(review);
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
}

beforeEach(() => {
  resetCalls();
  router.push.mockReset();
});
afterEach(() => {
  act(() => toast.remove());
  cleanup();
  window.history.replaceState(null, '', '/');
});

describe('the settings of one server', () => {
  it('are every setting that all servers have, by whether it has a value of its own', async () => {
    answerSettings({
      hosts: [settledHost({ settings_desired: { sandbox_memory_mib: 16384 } })],
      everyServer: { sandbox_memory_mib: 8192 },
    });
    await openSettings();
    const own = within(section('Only on this server')!);
    expect(own.getAllByRole('textbox')).toHaveLength(1);
    expect(own.getByLabelText('Memory')).toHaveValue('16');
    expect(own.getByText('Every server: 8 GiB')).toBeVisible();

    const same = within(section('Same as every server')!);
    expect(same.getByRole('link', { name: 'Change for every server' })).toHaveAttribute(
      'href',
      '/admin/settings/sandboxes',
    );
    for (const group of ['Size', 'Limits', 'Terminals', 'Files and commands', 'Server safety'])
      unfold(new RegExp(`^${group}$`));
    const shown = [...document.querySelectorAll('[data-setting]')].map((one) =>
      one.getAttribute('data-setting'),
    );
    expect(shown.sort()).toEqual(
      ['slots', ...Object.keys(USED)].map((key) => `server/runner-a/${key}`).sort(),
    );
    expect(same.getByText('Limits').parentElement).toHaveTextContent(/^Limits\d+ settings$/);
  });

  it('save as one, with the turns, and a value of its own moves to its own section', async () => {
    answerSettings();
    await openSettings();
    expect(section('Only on this server')).not.toBeInTheDocument();
    type('Turns at once', '6');
    unfold(/^Terminals$/);
    type('Terminals per server', '8');
    expect(within(saveBar()).getByText(/2 unsaved changes/)).toBeVisible();
    // What is saved decides where a row stands.
    expect(section('Same as every server')).toContainElement(control('Terminals per server'));
    await saveAll('More room for the evaluation');

    expect(savesSent()).toEqual([
      {
        note: 'More room for the evaluation',
        documents: [
          {
            document: 'server',
            host: 'runner-a',
            reviewed_revision: 3,
            changes: { slots: 6, terminal_max_sessions: 8 },
          },
        ],
      },
    ]);
    await waitFor(() =>
      expect(section('Only on this server')).toContainElement(control('Terminals per server')),
    );
    expect(screen.getByText('Not in use yet: Turns at once, Terminals per server.')).toBeVisible();
  });

  it.each([
    ['3', true],
    ['5', false],
  ])('go from 4 turns to %s, and those above finish first: %s', async (turns, finish) => {
    answerSettings({ hosts: [settledHost({ slots_desired: null, slots_total: 4 })] });
    await openSettings();
    type('Turns at once', turns);
    const review = await openReview();
    expect(review).toHaveTextContent('Turns at once');
    const warning = within(review).queryByText(/Turns above the new limit finish first/);
    expect(warning !== null).toBe(finish);
  });

  it('go back to what every server has, which is saved as no value', async () => {
    answerSettings({
      hosts: [settledHost({ settings_desired: { sandbox_cpu_millicores: 1250 } })],
      everyServer: { sandbox_cpu_millicores: 4000 },
    });
    await openSettings();
    expect(control('CPU')).toHaveValue('1.25');
    fireEvent.click(within(row('CPU')).getByRole('button', { name: 'Use here too' }));
    expect(control('CPU')).toHaveValue('4');
    const review = await openReview();
    expect(review).toHaveTextContent(/1\.25 cores.*4 cores, as every server/);
    saveIn(review);
    await waitFor(() =>
      expect(savesSent()[0].documents[0].changes).toEqual({ sandbox_cpu_millicores: null }),
    );
    // Its group opens, so that the row can be found where it went.
    await waitFor(() => expect(section('Only on this server')).not.toBeInTheDocument());
    expect(control('CPU')).toBeVisible();
    expect(control('CPU')).toHaveValue('4');
  });

  it('can be kept as the own value of the server while all have the same', async () => {
    answerSettings({ everyServer: { sandbox_memory_mib: 8192 } });
    await openSettings();
    unfold(/^Size$/);
    fireEvent.click(within(row('Memory')).getByRole('button', { name: /^About/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Keep this value here' }));
    await saveAll();
    expect(savesSent()[0].documents[0].changes).toEqual({ sandbox_memory_mib: 8192 });
  });

  it('say what a shorter time does to open terminals', async () => {
    answerSettings();
    await openSettings();
    unfold(/^Terminals$/);
    type('Close any terminal after', '2');
    const review = await openReview();
    expect(review).toHaveTextContent('Open terminals that are older are closed.');
  });

  it('refuse a value out of bounds under its row', async () => {
    answerSettings();
    await openSettings();
    type('Turns at once', '1');
    fireEvent.blur(control('Turns at once'));
    expect(within(row('Turns at once')).getByRole('alert')).toHaveTextContent('Between 2 and 128.');
    type('Turns at once', '129');
    fireEvent.blur(control('Turns at once'));
    expect(within(row('Turns at once')).getByRole('alert')).toBeVisible();
    expect(savesSent()).toEqual([]);
  });

  it('ask about one that somebody else changed meanwhile', async () => {
    const servers = answerSettings();
    await openSettings();
    unfold(/^Terminals$/);
    type('Terminals per server', '8');
    vi.mocked(api.saveConfiguration).mockImplementationOnce(async () => {
      servers.hosts = [
        settledHost({ settings_desired: { terminal_max_sessions: 32 }, settings_revision: 4 }),
      ];
      mocked.list.mockResolvedValue(pool(servers.hosts));
      throw new APIError(api.CONFIGURATION_CHANGED, 'Changed meanwhile.', 409, {
        settings: [
          {
            document: 'server',
            host: 'runner-a',
            key: 'terminal_max_sessions',
            value: 32,
            revision: 4,
            by: ADA.actor_label,
            at: '2026-12-29T10:00:00Z',
          },
        ],
      });
    });
    const review = await openReview();
    saveIn(review);
    expect(await within(review).findByText(/Ada Marsh/)).toBeVisible();
    fireEvent.click(within(review).getByRole('button', { name: 'Keep mine' }));
    saveIn(review);
    await waitFor(() => expect(savesSent()).toHaveLength(2));
    expect(savesSent()[1].documents[0]).toMatchObject({
      reviewed_revision: 4,
      changes: { terminal_max_sessions: 8 },
    });
  });

  it('claim nothing of a save whose answer was lost, which may have been made', async () => {
    answerSettings();
    await openSettings();
    type('Turns at once', '6');
    vi.mocked(api.saveConfiguration).mockImplementationOnce(async () => {
      answerSettings({ hosts: [settledHost({ slots_desired: 6, settings_revision: 4 })] });
      throw new APIError('NETWORK_ERROR', 'Failed to fetch');
    });
    saveIn(await openReview());
    const said = await screen.findByText(/^The answer was lost\./);
    expect(said).toHaveTextContent('The answer was lost. The page shows what is stored now.');
    expect(control('Turns at once')).toHaveValue('6');
  });

  it('keep what is typed while the servers are read again', async () => {
    const servers = answerSettings();
    await openSettings();
    type('Turns at once', '9');
    mocked.list.mockResolvedValue(pool([{ ...servers.hosts[0], slots_total: 5 }]));
    fireEvent(document, new Event('visibilitychange'));
    // The number of its installation, which is what stands there without the draft.
    await waitFor(() => expect(row('Turns at once')).toHaveTextContent(/now 5/));
    expect(control('Turns at once')).toHaveValue('9');
    expect(within(row('Turns at once')).getByText(/^Was/)).toBeVisible();
  });
});

describe('the turns at once', () => {
  it('are those of the installation until a number is saved', async () => {
    answerSettings({ hosts: [settledHost({ slots_total: 4 })] });
    await openSettings();
    expect(control('Turns at once')).toHaveValue('');
    expect(row('Turns at once')).toHaveTextContent('The number from its installation, now 4');
  });

  it('say that the host reports no limit', async () => {
    answerSettings({ hosts: [settledHost({ slots_total: null })] });
    await openSettings();
    expect(row('Turns at once')).toHaveTextContent('Limit not set');
  });

  it('are locked where auto-scaling sets them', async () => {
    answerSettings({
      hosts: [settledHost({ slots_total: 4 })],
      allocations: [
        managed({
          blocked_reasons: [
            {
              code: 'autoscaling_managed',
              message: 'Lifecycle is managed by CloudLab autoscaling.',
            },
          ],
        }),
      ],
    });
    await openSettings('resource-a');
    const turns = within(section('Capacity')!);
    expect(turns.getByText('Set by auto-scaling')).toBeVisible();
    expect(turns.getByText('4')).toBeVisible();
    expect(turns.queryByRole('textbox')).not.toBeInTheDocument();
  });
});

describe('what a server uses', () => {
  it('is said where it differs from what is saved, and why it does not take it up', async () => {
    const late = { settings_applied: { ...USED, sandbox_memory_mib: 4096 } };
    answerSettings({
      hosts: [settledHost({ ...late, status: 'offline' })],
      everyServer: { sandbox_memory_mib: 8192 },
    });
    await openSettings();
    expect(screen.getByText('Not in use yet: Memory. The server is offline.')).toBeVisible();
    unfold(/^Size$/);
    fireEvent.click(within(row('Memory')).getByRole('button', { name: /^About/ }));
    expect((await screen.findByText('In use now')).nextSibling).toHaveTextContent('4 GiB');
  });

  it('is not the saved number of turns while it reports none', async () => {
    answerSettings({ hosts: [settledHost({ slots_desired: 6, slots_total: null })] });
    await openSettings();
    expect(screen.getByText('Not in use yet: Turns at once.')).toBeVisible();
  });

  it('is not known before it has reported', async () => {
    answerSettings({ hosts: [settledHost({ settings_applied: null })] });
    await openSettings();
    expect(screen.getByText('The server has not reported which values it uses.')).toBeVisible();
    expect(screen.queryByText(/Not in use yet/)).not.toBeInTheDocument();
  });

  it('is named where it reports some and not others', async () => {
    const { terminal_max_sessions: _, ...reported } = USED;
    answerSettings({ hosts: [settledHost({ settings_applied: reported })] });
    await openSettings();
    expect(
      screen.getByText('The server has not reported what it uses for Terminals per server.'),
    ).toBeVisible();
  });
});

it('says that the reader is no administrator any more, where a save says so', async () => {
  answerSettings();
  await openSettings();
  type('Turns at once', '6');
  vi.mocked(api.saveConfiguration).mockRejectedValue(new APIError('FORBIDDEN', 'revoked', 403));
  saveIn(await openReview());
  expect(await screen.findByText('Admin access required')).toBeVisible();
});

describe('a server of several machines', () => {
  const machines = ['runner-a', 'runner-b'];
  const node = () =>
    screen
      .getAllByRole('combobox', { name: 'Node' })
      .find((item) => !item.closest('[hidden]')) as HTMLElement;

  async function openSecond() {
    answerSettings({
      hosts: machines.map((name) => settledHost({ host: name })),
      allocations: [
        managed({
          name: 'cedar',
          nodes: machines.map((name) => ({ ...nodeAddress, id: name, name, hosts: [name] })),
        }),
      ],
    });
    await openSettings('runner-b');
    await serverShown('cedar');
  }

  it('shows the one with the value that keeps a review from opening', async () => {
    await openSecond();
    type('Turns at once', '200');
    chooseOption(node(), 'runner-a');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(control('Turns at once')).toHaveValue('200'));
    expect(node()).toHaveTextContent('runner-b');
    await waitFor(() => expect(control('Turns at once')).toHaveFocus());
  });

  it('keeps what is entered for each, and saves all of it at once', async () => {
    await openSecond();
    type('Turns at once', '6');
    chooseOption(node(), 'runner-a');
    expect(control('Turns at once')).toHaveValue('');
    type('Turns at once', '9');
    chooseOption(node(), 'runner-b');
    expect(control('Turns at once')).toHaveValue('6');
    const review = await openReview();
    expect(within(review).getByText(/Server cedar, runner-a/)).toBeVisible();
    expect(within(review).getByText(/Server cedar, runner-b/)).toBeVisible();
    saveIn(review);
    await waitFor(() => expect(savesSent()).toHaveLength(1));
    expect(savesSent()[0].documents.map(({ host, changes }) => [host, changes])).toEqual([
      ['runner-a', { slots: 9 }],
      ['runner-b', { slots: 6 }],
    ]);
  });

  it('leaves out what was entered for one that is gone, and says so', async () => {
    await openSecond();
    type('Turns at once', '6');
    answerSettings({
      hosts: [settledHost()],
      allocations: [managed({ name: 'cedar' })],
    });
    fireEvent(document, new Event('visibilitychange'));
    expect(
      await screen.findByText(
        'Turns at once will not be saved. runner-b is not part of this server any more.',
      ),
    ).toBeVisible();
    expect(control('Turns at once')).toHaveValue('');
  });

  it('names the host that a machine runs on now, where it has another', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    onTestFinished(() => void vi.useRealTimers());
    const labels = { physical_host: 'elm' };
    answerSettings({ hosts: [settledHost({ labels })] });
    await openSettings();
    type('Turns at once', '6');
    const added = settledHost({ host: 'runner-new', labels });
    answerSettings({ hosts: [settledHost({ labels, status: 'offline' }), added] });
    await act(() => vi.advanceTimersByTimeAsync(POOL_REFRESH_MS));
    const left = 'Turns at once will not be saved. This page has the settings of runner-new now.';
    expect(await screen.findByText(left)).toBeVisible();
  });
});

describe('the address of a setting', () => {
  it('unfolds its group and goes to its row', async () => {
    answerSettings();
    window.history.replaceState(null, '', '/admin/servers/runner-a/settings#terminal_max_sessions');
    await openSettings();
    await waitFor(() => expect(control('Terminals per server')).toHaveFocus());
    expect(control('Terminals per server')).toBeVisible();
  });
});

it('works out the settings of a server again only once something is read', async () => {
  answerSettings({ allocations: [managed({ allowed_actions: ['policy', 'retire'] })] });
  await openSettings();
  vi.mocked(settingsOf).mockClear();
  // The page itself is drawn anew for its menu's dialog. The one that removes a server reads it.
  await chooseAction('Release server');
  expect(await screen.findByRole('dialog')).toBeVisible();
  expect(settingsOf).not.toHaveBeenCalled();
});

describe('settings that cannot be read', () => {
  it('say why, and are read again', async () => {
    answerSettings();
    vi.mocked(api.getConfiguration).mockRejectedValue(new Error('Gateway down'));
    openServer('runner-a', 'settings');
    expect(await screen.findByText(/Could not read the settings: Gateway down/)).toBeVisible();
    answerSettings();
    fireEvent.click(screen.getByRole('button', { name: /Retry|Try again/ }));
    expect(await screen.findByRole('region', { name: 'Capacity' })).toBeVisible();
  });

  it('are said to be missing where a control plane does not name the turns at once', async () => {
    answerSettings();
    const { server: _, ...before } = configurationOf();
    vi.mocked(api.getConfiguration).mockResolvedValue(before as api.Configuration);
    openServer('runner-a', 'settings');
    expect(await screen.findByRole('region', { name: 'Same as every server' })).toBeVisible();
    expect(
      screen.getByText('Could not read how many turns this server runs at once.'),
    ).toBeVisible();
  });

  it('are waited for only on a tab that shows them', async () => {
    answerSettings({ allocations: [managed()] });
    const settings = deferred<api.Configuration>();
    vi.mocked(api.getConfiguration).mockReturnValue(settings.promise);
    const { showTab } = openServer('runner-a');
    await serverShown('CloudLab experiment');
    // Nothing is said on them either, as that they wait for it.
    expect(document.querySelector('[data-outline]')).not.toBeInTheDocument();
    expect(screen.queryByText(/^Could not read how/)).not.toBeInTheDocument();
    showTab('settings');
    await waitFor(() => expect(document.querySelector('[data-outline]')).toBeInTheDocument());
    settings.resolve(configurationOf());
    expect(await screen.findByRole('region', { name: 'Capacity' })).toBeVisible();
  });
});
