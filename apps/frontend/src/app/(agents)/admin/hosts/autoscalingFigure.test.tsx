// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';

import { StatStrip } from '@/components/ui/StatStrip';
import type { CloudLabAutoscalingSnapshot } from '@/lib/api/compute';
import { autoscalingMember, autoscalingPool } from '@/test/autoscaling';

import { Figure } from '../Figure';
import { autoscalingFigure } from './autoscalingFigure';

afterEach(cleanup);

/** The figure as it reads, a line for each of its two, and the sentence under the pointer. */
function shown(pool: CloudLabAutoscalingSnapshot) {
  render(
    <StatStrip label="Servers">
      <Figure label="Auto-scaling" onOpen={() => undefined} read={{ data: pool, error: null }}>
        {autoscalingFigure}
      </Figure>
    </StatStrip>,
  );
  const lines = screen.getAllByRole('definition').map((line) => line.textContent);
  const title = screen.getByRole('button').getAttribute('title');
  cleanup();
  return { lines, title };
}

/** Three are there or on their way. */
const three = [
  autoscalingMember('one'),
  autoscalingMember('two', 'retiring'),
  autoscalingMember('three', 'blocked'),
  autoscalingMember('coming', 'provisioning'),
  autoscalingMember('gone', 'released'),
  { ...autoscalingMember('failed', 'retiring'), given_up: true },
];
const decided = (last_decision: Record<string, unknown>, policy = {}) => ({
  ...autoscalingPool(policy, { last_decision }),
  members: three,
});

it('is off, or on with the servers it holds and may hold', () => {
  const off = autoscalingPool({ enabled: false }, { last_decision: { action: 'disabled' } });
  expect(shown(off).lines).toEqual(['Off']);
  // The servers it added stay when it is turned off.
  expect(shown({ ...off, members: three }).lines).toEqual(['Off', '3 servers']);
  expect(shown(autoscalingPool()).lines).toEqual(['On', '0 servers, 6 at most']);
  expect(shown(decided({ action: 'steady' })).lines).toEqual(['On', '3 servers, 6 at most']);
  // Just turned on, before the controller has looked.
  expect(shown(decided({ action: 'disabled' })).lines[0]).toBe('On');
});

it('says that the controller has stopped looking, whatever it said last', () => {
  const after = (minutes: number, runtime = {}, policy = {}) => {
    const observed_at = new Date(Date.now() - minutes * 60_000).toISOString();
    return shown(autoscalingPool(policy, { observed_at, ...runtime })).lines;
  };
  expect(after(9)[0]).toBe('On');
  expect(after(11)).toEqual(['Not working', 'Last looked 11m ago']);
  const blocked = { blocker_code: 'failed_servers', blocker_message: 'Three failed.' };
  expect(after(180, blocked)).toEqual(['Not working', 'Last looked 3h ago']);
  expect(after(0, { observed_at: null })).toEqual(['Not working', 'Has not looked yet']);
  expect(after(180, {}, { enabled: false })).toEqual(['Off']);
});

it('says what it is doing', () => {
  for (const action of ['acquire_in_progress', 'scale_up_minimum', 'scale_up_pressure'])
    expect(shown(decided({ action })).lines).toEqual(['Adding a server', '3 servers, 6 at most']);
  for (const action of ['retire_in_progress', 'scale_down_idle', 'release_short_of_storage'])
    expect(shown(decided({ action })).lines[0]).toBe('Removing a server');
});

it('says why it adds none though turns wait, with the whole sentence under the pointer', () => {
  const held = (code: string) => shown(decided({ action: 'hold', code, message: `${code}.` }));
  expect(held('at_maximum')).toEqual({
    lines: ['Cannot grow', 'At its maximum of 6'],
    title: 'at_maximum.',
  });
  expect(held('server_short_of_storage').lines).toEqual(['Cannot grow', 'A server lacks room']);
  expect(held('cooldown').lines).toEqual(['Waiting', 'In its cooldown']);
  // A reason that a newer control plane gives.
  expect(held('something_new')).toEqual({
    lines: ['Cannot grow', '3 servers, 6 at most'],
    title: 'something_new.',
  });
});

it('says what stopped it', () => {
  const stopped = (blocker_code: string, last_decision = {}) =>
    shown(
      autoscalingPool({}, { blocker_code, blocker_message: 'Resolve it first.', last_decision }),
    );
  expect(stopped('acquire_blocked')).toEqual({
    lines: ['Stopped', 'Needs a decision'],
    title: 'Resolve it first.',
  });
  expect(stopped('retire_unknown').lines[1]).toBe('Needs a decision');
  expect(stopped('placement_pinned').lines[1]).toBe('One server is chosen');
  expect(stopped('failed_servers', { failed_servers: { count: 3 } }).lines[1]).toBe(
    '3 servers failed',
  );
  expect(stopped('autoscaling_at_capacity').lines[1]).toBe('At its maximum');
  expect(stopped('something_new')).toEqual({
    lines: ['Stopped', 'Last step refused'],
    title: 'Resolve it first. (something_new)',
  });
});
