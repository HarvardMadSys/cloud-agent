// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { APIError } from '@/lib/utils/errors';
import {
  retryAutoscaling,
  type CloudLabAutoscalingMember,
  type CloudLabAutoscalingSnapshot,
} from '@/lib/api/compute';
import { autoscalingMember, autoscalingPool } from '@/test/autoscaling';

import { answeredNow, type PoolAnswer } from '../reads/servers';
import { AutoscalingDrawer } from './AutoscalingDrawer';

vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  retryAutoscaling: vi.fn(),
}));

const NOON = '2026-10-11T12:00:00Z';
const LATER = '2026-10-11T12:05:00Z';

beforeEach(() => {
  vi.useFakeTimers({ now: Date.parse(NOON) + 60_000 });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.useRealTimers();
});

const NAMES = new Map([['a', 'cedar']]);

function open(data: CloudLabAutoscalingSnapshot | null, error: string | null = null) {
  const onClose = vi.fn();
  render(<Opened first={data} error={error} onClose={onClose} />);
  return onClose;
}

/** Gives the drawer what another read answers. */
let replaceRead: (pool: PoolAnswer) => void;
/** Reads the pool again: what it takes is given the newer answer. */
const reread = vi.fn<(replace: (pool: PoolAnswer) => void) => void>();
function Opened({
  first,
  error,
  onClose,
}: {
  first: CloudLabAutoscalingSnapshot | null;
  error: string | null;
  onClose: () => void;
}) {
  const [data, replace] = useState(() => first && answeredNow(first));
  replaceRead = replace;
  const [closed, setClosed] = useState(false);
  if (closed) return null;
  const read = { data, error, replace, retry: () => reread(replace) };
  const close = () => {
    setClosed(true);
    onClose();
  };
  return <AutoscalingDrawer read={read} names={NAMES} onClose={close} />;
}

/** A row's value, by its label. */
const fact = (label: string) =>
  within(screen.getByLabelText('Now')).getByText(label).closest('div')!.querySelector('dd');
const server = (name: string) => screen.getByRole('link', { name }).closest('li')!;

type Slots = CloudLabAutoscalingSnapshot['runtime']['slot_status'][number];
const slots = (id: string, changes: Partial<Slots> = {}): Slots => ({
  allocation_id: id,
  host: id,
  desired_slots: 6,
  applied_slots: 6,
  blocker_code: null,
  readiness: 'ready',
  ...changes,
});
const member = (id: string, changes: Partial<CloudLabAutoscalingMember> = {}) => ({
  ...autoscalingMember(id),
  host: `host-${id}`,
  ...changes,
});

describe('the drawer of auto-scaling', () => {
  it('says all that the controller last saw and decided', () => {
    open({
      ...autoscalingPool(
        {},
        {
          observed_at: NOON,
          queue_pressure: 3,
          pressure_since: NOON,
          cooldown_until: LATER,
          last_decision: { action: 'hold', code: 'cooldown', message: 'Turns wait for it.' },
          last_decision_at: NOON,
          slot_status: [slots('a'), slots('b', { applied_slots: 4 })],
        },
      ),
      members: [member('a'), member('b'), member('c', { state: 'provisioning' })],
    });
    const drawer = screen.getByRole('dialog', { name: 'Auto-scaling' });
    expect(drawer).toHaveTextContent('Observed');
    expect(within(drawer).getByText('Waiting')).toBeInTheDocument();
    expect(within(drawer).getByText('Turns wait for it.')).toBeInTheDocument();
    expect(fact('Servers')).toHaveTextContent('2 ready, 1 being added');
    expect(fact('Servers allowed')).toHaveTextContent('2 to 6');
    expect(fact('Turns at once')).toHaveTextContent('10');
    expect(fact('Turns for a new server')).toHaveTextContent(/^3 waiting, since \d\d:00$/);
    expect(fact('Last decision')).toHaveTextContent(/^No new server yet\d\d:00$/);
    expect(fact('Cooldown')).toHaveTextContent(/^Until \d\d:05$/);
    // The controller keeps the time after it has passed.
    act(() => vi.advanceTimersByTime(5 * 60_000));
    expect(fact('Cooldown')).toHaveTextContent(/^None$/);
    expect(within(drawer).queryByText('Failed servers')).not.toBeInTheDocument();
    expect(within(drawer).getByRole('link', { name: 'Settings' })).toHaveAttribute(
      'href',
      '/admin/settings/auto-scaling',
    );
  });

  it('says each server it added, with what keeps it from work', () => {
    open({
      ...autoscalingPool(
        {},
        {
          slot_status: [
            slots('a', { applied_slots: 4 }),
            slots('b', { blocker_code: 'capacity_stale', readiness: 'unsized' }),
            slots('quiet', { blocker_code: 'host_heartbeat_stale', readiness: 'silent' }),
            slots('new', {
              blocker_code: 'host_not_ready',
              readiness: 'settling',
              desired_slots: null,
              applied_slots: null,
            }),
          ],
        },
      ),
      members: [
        member('gone', { state: 'released' }),
        member('a', { moving_out: true, latest_operation_message: 'Renewed.' }),
        member('b'),
        member('quiet'),
        member('new', { state: 'provisioning', latest_operation_message: 'Waits for a node.' }),
      ],
    });
    expect(fact('Servers')).toHaveTextContent(
      '1 ready, 1 without a limit, 1 not reporting, 1 being added',
    );
    expect(server('cedar')).toHaveTextContent(
      'cedarReady, moving outprofile-a · 4 turns at once, changing to 6Renewed.',
    );
    expect(screen.getByRole('link', { name: 'cedar' })).toHaveAttribute('href', '/admin/servers/a');
    expect(server('host-b')).toHaveTextContent('the last report of its host is old.');
    expect(server('host-quiet')).toHaveTextContent('Not reporting');
    expect(server('host-quiet')).toHaveTextContent('it still takes a place under the maximum');
    expect(server('host-new')).toHaveTextContent(
      /^host-newBeing addedprofile-aIts limit is not confirmed: its host is not ready\.Waits for a node\.$/,
    );
    // Only what takes turns now is in the sum.
    expect(fact('Turns at once')).toHaveTextContent(/^4$/);

    expect(screen.queryByRole('link', { name: 'host-gone' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show 1 removed' }));
    expect(server('host-gone')).toHaveTextContent(/^host-goneRemovedprofile-a$/);
  });

  it('counts the turns of the servers that take some', () => {
    open({
      ...autoscalingPool(
        {},
        {
          slot_status: [
            slots('a', { applied_slots: 4 }),
            // Its limit stays while nothing is checked.
            slots('b', { applied_slots: 5, blocker_code: 'autoscaling_inactive' }),
            slots('held', { blocker_code: 'awaiting_host_apply', readiness: 'settling' }),
            slots('stuck'),
          ],
        },
      ),
      members: [member('a'), member('b'), member('held'), member('stuck', { state: 'blocked' })],
    });
    expect(fact('Turns at once')).toHaveTextContent(/^9$/);
    fireEvent.click(screen.getByRole('button', { name: 'About Turns at once' }));
    expect(screen.getByText(/has no confirmed limit is not counted/)).toBeInTheDocument();
  });

  it('says when the controller looked by the clock of the server', () => {
    // The browser's is a quarter of an hour ahead.
    vi.setSystemTime(Date.parse(LATER) + 15 * 60_000);
    open({ ...autoscalingPool({}, { observed_at: NOON }), observed_at: LATER });
    expect(screen.getByRole('dialog')).toHaveTextContent('Observed 5m ago');
    expect(screen.getByText('On')).toBeInTheDocument();
  });

  it('leads to the account whose token it waits for', () => {
    const why = 'The pool adds and removes no servers until its account Main has its token again.';
    const stopped = {
      blocker_code: 'account_needs_token',
      blocker_message: why,
      last_decision: { action: 'blocked', reason: 'account_needs_token', account: 'Main' },
    };
    open(autoscalingPool({ connection_id: 'main' }, stopped));
    expect(screen.getByText(why)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open the account' })).toHaveAttribute(
      'href',
      '/admin/settings/servers/cloud-accounts?edit=main',
    );
    cleanup();
    open(autoscalingPool({ connection_id: 'main', enabled: false }, stopped));
    expect(screen.queryByRole('link', { name: 'Open the account' })).not.toBeInTheDocument();
  });

  it('says that the controller has stopped looking, and what it said last', () => {
    const blocker = { blocker_code: 'acquire_blocked', blocker_message: 'Decide about cedar.' };
    open(autoscalingPool({}, { observed_at: '2026-10-11T09:00:00Z', ...blocker }));
    expect(screen.getByRole('dialog')).toHaveTextContent('Observed 3h ago');
    expect(screen.getByText('Not working')).toBeInTheDocument();
    expect(screen.getByText(/from its last look/)).toBeInTheDocument();
    expect(screen.getByText('Decide about cedar.')).toBeInTheDocument();
  });

  it('says what it gave up on and why, and each thing once', () => {
    const failed_servers = { count: 2, unplaced: 1, reason: 'No SSH keys.', failed_at: NOON };
    const members = [
      member('a', {
        state: 'retiring',
        given_up: true,
        latest_acquire_failure: 'No SSH keys.',
        latest_operation_message: 'Deleting it.',
      }),
    ];
    open({
      ...autoscalingPool({}, { last_decision: { action: 'steady', failed_servers } }),
      members,
    });
    expect(fact('Servers')).toHaveTextContent('1 given up');
    expect(server('cedar')).toHaveTextContent('Given upprofile-aNo SSH keys.Deleting it.');
    expect(fact('Failed servers')).toHaveTextContent(/^2 in a rowNo SSH keys\.\d\d:00$/);
    expect(fact('No node placed')).toHaveTextContent('1 in a row');
    cleanup();

    const why = '3 servers in a row failed. Why the last one failed: No SSH keys.';
    open(
      autoscalingPool(
        {},
        {
          blocker_code: 'failed_servers',
          blocker_message: why,
          last_decision: { action: 'blocked', failed_servers: { ...failed_servers, count: 3 } },
        },
      ),
    );
    expect(screen.getByText('Stopped')).toBeInTheDocument();
    expect(screen.getAllByText(/No SSH keys/)).toHaveLength(1);
    expect(fact('Failed servers')).toHaveTextContent(/^3 in a row\d\d:00$/);
    expect(fact('Last decision')).toHaveTextContent('No new server');
  });

  describe('Try again', () => {
    const failed = (count: number) => ({
      last_decision: { action: count ? 'blocked' : 'steady', failed_servers: { count } },
    });
    const stopped = { blocker_code: 'failed_servers', blocker_message: 'Three failed.' };
    const button = () => screen.queryByRole('button', { name: 'Try again' });

    it('starts the pool that failed servers have stopped', async () => {
      let answer = (_: CloudLabAutoscalingSnapshot) => {};
      vi.mocked(retryAutoscaling).mockReturnValue(new Promise((resolve) => (answer = resolve)));
      open(autoscalingPool({}, { ...stopped, ...failed(3) }));
      act(() => button()!.focus());
      fireEvent.click(button()!);
      fireEvent.click(button()!);
      expect(retryAutoscaling).toHaveBeenCalledTimes(1);
      expect(button()).toHaveAttribute('aria-busy', 'true');
      await act(async () => answer(autoscalingPool({}, failed(0))));
      expect(button()).toBeNull();
      expect(screen.queryByText('Three failed.')).toBeNull();
      expect(screen.queryByText('Stopped')).toBeNull();
      // The state has the focus of the button that is gone.
      expect(document.activeElement).toHaveTextContent(/^On$/);
      expect(reread).toHaveBeenCalledTimes(1);
    });

    it('ends the same way if a read finds the pool running while the request is out', async () => {
      const said = vi.spyOn(toast, 'error');
      let refuse = (_: Error) => {};
      vi.mocked(retryAutoscaling).mockReturnValue(new Promise((_, reject) => (refuse = reject)));
      open(autoscalingPool({}, { ...stopped, ...failed(3) }));
      act(() => button()!.focus());
      fireEvent.click(button()!);
      act(() => replaceRead(answeredNow(autoscalingPool({}, failed(0)))));
      expect(button()).toBeNull();
      expect(document.activeElement).toHaveTextContent(/^On$/);
      // Somebody else was first, so there is nothing left to say.
      await act(async () =>
        refuse(new APIError('autoscaling_nothing_to_retry', 'There is nothing to try again.', 409)),
      );
      expect(screen.queryByRole('alert')).toBeNull();
      expect(said).not.toHaveBeenCalled();
    });

    it('takes no second press of a double click where the button was', async () => {
      vi.mocked(retryAutoscaling).mockResolvedValue(autoscalingPool({}, failed(0)));
      open(autoscalingPool({}, { ...stopped, ...failed(3) }));
      act(() => button()!.focus());
      const place = vi.spyOn(button()!.parentElement!, 'getBoundingClientRect');
      place.mockReturnValue(new DOMRect(0, 100, 300, 150));
      fireEvent.click(button()!, { detail: 1 });
      await act(async () => {});
      const pressed = vi.fn();
      const now = document.activeElement!;
      now.addEventListener('click', pressed);
      for (const press of [fireEvent.pointerDown, fireEvent.mouseDown, fireEvent.click])
        expect(press(now, { clientX: 20, clientY: 220, detail: 2 })).toBe(false);
      expect(pressed).not.toHaveBeenCalled();
      // A key, a press elsewhere and a later one do what they do.
      fireEvent.click(now, { clientX: 20, clientY: 220, detail: 0 });
      fireEvent.click(now, { clientX: 20, clientY: 260, detail: 1 });
      act(() => void vi.advanceTimersByTime(500));
      fireEvent.click(now, { clientX: 20, clientY: 220, detail: 1 });
      expect(pressed).toHaveBeenCalledTimes(3);
    });

    it('is as old as its answer where nothing newer is read', async () => {
      vi.mocked(retryAutoscaling).mockResolvedValue(autoscalingPool({}, failed(0)));
      open(autoscalingPool({}, { ...stopped, ...failed(3) }));
      act(() => void vi.advanceTimersByTime(5 * 60_000));
      expect(screen.getByRole('dialog')).toHaveTextContent('Observed 5m ago');
      fireEvent.click(button()!);
      await act(async () => {});
      expect(screen.getByRole('dialog')).toHaveTextContent('Observed just now');
      act(() => void vi.advanceTimersByTime(20 * 60_000));
      expect(screen.getByRole('dialog')).toHaveTextContent('Observed 20m ago');
      expect(screen.queryByText('Not working')).toBeNull();
    });

    it('says why it could not, and reads the pool again', async () => {
      const why = 'There is nothing to try again.';
      vi.mocked(retryAutoscaling).mockRejectedValue(
        new APIError('autoscaling_nothing_to_retry', why, 409),
      );
      open(autoscalingPool({}, { ...stopped, ...failed(3) }));
      fireEvent.click(button()!);
      await act(async () => {});
      expect(screen.getByRole('alert')).toHaveTextContent(
        `Could not start auto-scaling again. ${why}`,
      );
      expect(button()).toHaveAttribute('aria-busy', 'false');
      expect(reread).toHaveBeenCalledTimes(1);
    });

    it.each([
      [
        'another administrator was first',
        new APIError('autoscaling_nothing_to_retry', 'There is nothing to try again.', 409),
      ],
      ['its answer was lost', new TypeError('Failed to fetch')],
    ])('forgets why it could not once the pool runs, as when %s', async (_, cause) => {
      vi.mocked(retryAutoscaling).mockRejectedValue(cause);
      open(autoscalingPool({}, { ...stopped, ...failed(3) }));
      fireEvent.click(button()!);
      await act(async () => {});
      expect(screen.getByRole('alert')).toBeInTheDocument();
      const [replace] = reread.mock.calls[0];
      act(() => replace(answeredNow(autoscalingPool({}, failed(0)))));
      expect(screen.queryByRole('alert')).toBeNull();
      // The next stop is another one.
      act(() => replace(answeredNow(autoscalingPool({}, { ...stopped, ...failed(3) }))));
      expect(button()).toBeInTheDocument();
      expect(screen.queryByRole('alert')).toBeNull();
    });

    it('says why it could not after the drawer was closed', async () => {
      const said = vi.spyOn(toast, 'error');
      let refuse = (_: Error) => {};
      vi.mocked(retryAutoscaling).mockReturnValue(new Promise((_, reject) => (refuse = reject)));
      open(autoscalingPool({}, { ...stopped, ...failed(3) }));
      fireEvent.click(button()!);
      fireEvent.click(screen.getByRole('button', { name: 'Close' }));
      expect(screen.queryByRole('dialog')).toBeNull();
      await act(async () => refuse(new APIError('unavailable', 'The database is away.', 503)));
      expect(said).toHaveBeenCalledExactlyOnceWith(
        'Could not start auto-scaling again. The database is away.',
      );
      expect(reread).toHaveBeenCalledTimes(1);
    });

    it('is there for nothing else', () => {
      const blocked = { blocker_code: 'acquire_blocked', blocker_message: 'Decide.' };
      for (const pool of [
        autoscalingPool({}, failed(2)),
        autoscalingPool({}, blocked),
        autoscalingPool({ enabled: false }, { ...stopped, ...failed(3) }),
      ]) {
        open(pool);
        expect(button()).toBeNull();
        cleanup();
      }
    });
  });

  it('is plain while it is off, and before the controller has looked', () => {
    open(autoscalingPool({ enabled: false }, { last_decision: {}, observed_at: null }));
    expect(screen.getByText('Not observed yet')).toBeInTheDocument();
    expect(fact('Servers')).toHaveTextContent('None');
    expect(fact('Turns for a new server')).toHaveTextContent('None');
    expect(fact('Last decision')).toHaveTextContent('None yet');
    expect(fact('Cooldown')).toHaveTextContent('None');
    expect(screen.queryByRole('heading', { name: 'Servers it added' })).not.toBeInTheDocument();
  });

  it('says why there is no newer reading, and closes', () => {
    const onClose = open(null, 'Could not be read.');
    expect(screen.getByRole('alert')).toHaveTextContent(/^Could not be read\.$/);
    expect(screen.queryByLabelText('Now')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalled();
    cleanup();
    open(autoscalingPool(), 'Could not be read.');
    expect(screen.getByRole('alert')).toHaveTextContent('from the previous read');
    expect(fact('Servers allowed')).toHaveTextContent('2 to 6');
  });
});
