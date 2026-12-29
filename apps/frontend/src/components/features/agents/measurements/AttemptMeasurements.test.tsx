// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
// No user-event dependency in this repo; fireEvent is the house click.
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentAttemptTrajectoryApi } from '@/lib/api/agents';
import type { Span } from '@/lib/api/agents/spans';
import { attemptLog, attemptTrajectory, call, observed, span } from '@/test/trajectories';
import { turnRows } from '../adapt/turnRows';
import type { AgentEvent } from '../types';
import { AttemptMeasurements } from './AttemptMeasurements';
import { toolTimings } from './toolTimings';

afterEach(cleanup);

function show(events: AgentEvent[], attempt?: AgentAttemptTrajectoryApi) {
  return render(<AttemptMeasurements timings={toolTimings(events)} attempt={attempt} />);
}

describe('AttemptMeasurements', () => {
  it('renders nothing at all when there is nothing honest to say', () => {
    expect(show([]).container).toBeEmptyDOMElement();
    expect(show([], attemptTrajectory(7, { spans: [observed()] })).container).toBeEmptyDOMElement();
  });

  it('reveals a full tool detail and labels its timing as approximate', () => {
    const fullDetail = 'git -C /workspace/repositories/acme-widgets status --short --branch';
    const status = call('Bash', { command: fullDetail }, 'ok', { duration_ms: 15_000 });
    show(turnRows([attemptLog([status])]));
    const detail = screen.getByTitle(fullDetail);
    fireEvent.click(detail);
    expect(detail.parentElement).toHaveAttribute('open');
    expect(detail).toHaveTextContent(fullDetail);
    expect(screen.getByRole('region', { name: 'Tool call measurements' })).toHaveAttribute(
      'tabindex',
      '0',
    );
    expect(screen.getByText('15s')).toBeInTheDocument();
    expect(screen.getByTitle('Approximate duration')).toHaveTextContent('15s');
  });
});

describe('what the spans say of each call and process', () => {
  const STARTED_AT = '2026-08-19T10:00:00.000Z';
  const EVENTS = turnRows([
    attemptLog(
      [
        call('Bash', { command: 'cargo build' }, 'compiled', { duration_ms: 9_500 }),
        call('Read', 'src/main.rs', 'fn main', { duration_ms: 35 }),
      ],
      { attempt_id: 7 },
    ),
  ]);

  const LONG = span(1, 'tool', {
    name: 'Bash',
    duration_ms: 9_500,
    facts: { cpu_usec: 4_400_000, mem_peak_bytes: 283_115_520 },
  });
  const SHORT = span(2, 'tool', { name: 'Read', duration_ms: 35 });
  const TINY = span(3, 'process', {
    name: 'tiny',
    parent: LONG.no,
    started_at: '2026-08-19T10:00:00.012Z',
    duration_ms: 1,
    clock: 'exact',
    facts: { pid: 412, executable: '/bin/tiny', exit_code: 0 },
  });

  const measured = (spans: Span[], fields: Partial<AgentAttemptTrajectoryApi> = {}) =>
    attemptTrajectory(7, { started_at: STARTED_AT, spans, ...fields });
  const rowOf = (text: string) => within(screen.getByText(text).closest('tr')!);

  it('shows measured and unavailable resources, ranks calls and marks approximate timing', () => {
    show(EVENTS, measured([LONG, SHORT]));

    expect(screen.getByText('4.4s')).toBeInTheDocument();
    expect(screen.getByText('270MB')).toBeInTheDocument();
    // Nothing unmeasured is a measured 0.
    expect(screen.getAllByText('—')).toHaveLength(4);
    expect(screen.getAllByTitle('Not available').length).toBeGreaterThan(0);
    expect(screen.queryByText('0s')).toBeNull();
    expect(screen.queryByText('0B')).toBeNull();
    expect(screen.getByText(/Longest call:/)).toBeInTheDocument();
    expect(screen.getAllByText('Bash').length).toBeGreaterThan(1);
    expect(screen.getAllByTitle('Approximate duration')).toHaveLength(2);
  });

  it('renders and ranks the measured duration instead of the wider one its row has', () => {
    show(EVENTS, measured([{ ...LONG, clock: 'exact', duration_ms: 10 }, SHORT]));

    expect(screen.getByText('10ms')).toBeInTheDocument();
    expect(screen.queryByText('9.5s')).toBeNull();
    expect(screen.getByText(/Longest call:/)).toHaveTextContent('Read · 35ms');
    // Only the duration that was not directly measured is approximate.
    expect(rowOf('cargo build').queryByTitle('Approximate duration')).toBeNull();
    expect(rowOf('src/main.rs').getByTitle('Approximate duration')).toHaveTextContent('35ms');
  });

  it('times a call that returned after its span was read by its row', () => {
    show(EVENTS, measured([{ ...LONG, state: 'open', duration_ms: null }]));

    expect(rowOf('cargo build').getByTitle('Approximate duration')).toHaveTextContent('9.5s');
    expect(screen.queryByText('unfinished')).toBeNull();
  });

  it('says where the turn\u2019s time actually went', () => {
    show(EVENTS, measured([LONG, SHORT], { duration_ms: 3_559_000, tool_time_ms: 49_600 }));

    expect(screen.getByText(/on other work/)).toBeInTheDocument();
    expect(screen.getByText('49.6s')).toBeInTheDocument();
  });

  it('does not invent a split when the tool time was never measured', () => {
    show(EVENTS, measured([LONG], { duration_ms: 3_559_000 }));

    expect(screen.queryByText(/on other work/)).toBeNull();
  });

  it('renders dashes rather than nothing when no measurement was reported', () => {
    // Every turn recorded before this shipped, and every turn on a host whose
    // daemon could not be read.
    show(EVENTS, measured([]));

    expect(screen.getAllByText('—')).toHaveLength(6);
    expect(screen.getAllByTitle('Not available').length).toBeGreaterThan(0);
  });

  it('renders a sub-tick process delivered by the guest observer', () => {
    show(EVENTS, measured([observed(), LONG, SHORT, TINY]));

    expect(screen.getByRole('columnheader', { name: 'Program' })).toBeInTheDocument();
    const row = rowOf('/bin/tiny');
    expect(row.getByText('+12ms')).toBeInTheDocument();
    // Its exit code, and the place of the call it started during.
    expect(
      row
        .getAllByRole('cell')
        .slice(-2)
        .map((cell) => cell.textContent),
    ).toEqual(['0', '1']);
    expect(screen.queryByText(/Process data is incomplete/)).toBeNull();
  });

  it('does not present a lossy guest observation as a complete process census', () => {
    const lossy = observed({ process_observation_complete: false, process_events_lost: 2 });
    show(EVENTS, measured([lossy, LONG, SHORT, TINY]));

    expect(screen.getByText(/Process data is incomplete/)).toBeInTheDocument();
    expect(screen.getByTitle(/At least this many processes/)).toHaveTextContent(/^1$/);
  });

  it('shows loss explicitly even when no process row survived', () => {
    show([], measured([observed({ process_events_lost: 1 })]));

    expect(screen.getByText(/Process data is incomplete/)).toBeInTheDocument();
    expect(screen.queryByText(/No processes were recorded/)).toBeNull();
  });

  it('shows what each guest process consumed at exit', () => {
    const facts = {
      executable: '/usr/bin/dd',
      cpu_usec: 15_000,
      mem_peak_bytes: 2_228_224,
      io_read_bytes: 0,
      io_write_bytes: 8_388_608,
    };
    show([], measured([observed(), { ...TINY, facts }]));

    const row = rowOf('/usr/bin/dd');
    expect(row.getByText('15ms')).toBeInTheDocument();
    expect(row.getByText('2.1MB')).toBeInTheDocument();
    expect(row.getByText('r0B w8MB')).toBeInTheDocument();
  });

  it('keeps process details reachable without a tool event, leaving a running process blank', () => {
    const running: Span = {
      ...TINY,
      parent: 0,
      state: 'open',
      duration_ms: null,
      facts: { pid: 412, executable: '/bin/tiny' },
    };
    show([], measured([observed(), running]));

    expect(screen.getByRole('columnheader', { name: 'Program' })).toBeInTheDocument();
    expect(screen.queryByText('Processes')).toBeNull();
    const row = rowOf('/bin/tiny');
    expect(row.getByText('still running')).toBeInTheDocument();
    // CPU, peak RSS, I/O, exit code and tool calls: five dashes, no zeros.
    expect(row.getAllByText('—')).toHaveLength(5);
  });

  it('says that what a call used is that of its own processes', () => {
    show(EVENTS, measured([observed(), LONG, SHORT, TINY]));

    const long = rowOf('cargo build');
    expect(long.getAllByText('ᵖ')).toHaveLength(2);
    expect(long.getAllByTitle(/^Child processes only/)).toHaveLength(2);
    expect(rowOf('src/main.rs').queryByText('ᵖ')).toBeNull();
  });

  it('marks a call whose processes were not all its own as a floor', () => {
    const partial = { ...LONG, facts: { ...LONG.facts, process_resources_partial: true } };
    show(EVENTS, measured([observed(), partial, SHORT, TINY]));

    const [cpu, memory] = rowOf('cargo build').getAllByTitle(/^At least this much/);
    expect(cpu).toHaveTextContent('4.4s');
    expect(memory).toHaveTextContent('270MB');
  });
});
