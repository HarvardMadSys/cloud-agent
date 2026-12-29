// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
// No user-event dependency in this repo; fireEvent is the house click.
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentAttemptTrajectoryApi } from '@/lib/api/agents';
import type { Span } from '@/lib/api/agents/spans';
import { jobRow } from '@/test/agentJobs';
import { attemptTrajectory, observed, span } from '@/test/trajectories';
import { toDisplayJob } from '../adapt/jobAdapter';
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
    show([
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: fullDetail,
        id: 't1',
        at: '2026-08-19T10:00:00.000Z',
      },
      {
        kind: 'tool_result',
        text: 'ok',
        toolUseId: 't1',
        isError: false,
        at: '2026-08-19T10:00:15.000Z',
      },
    ]);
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

describe('the per-tool table on real data', () => {
  // Through the real adapter, which folds a tool_result into its tool_use row and drops the
  // result.
  const apiJob = jobRow({
    id: 'ajob_1',
    repo: 'o/r',
    task_prompt: 'build it',
    runtime: 'claude-code',
    model: 'glm-4.6',
    base_sha: 'abc1234',
    state: 'succeeded',
    cancel_requested: false,
    current_attempt_id: 7,
    telemetry_attempt_id: 7,
    published_pr_url: null,
    detail: null,
    created_at: '2026-08-19T10:00:00.000Z',
    updated_at: '2026-08-19T10:01:00.000Z',
  });

  const apiEvents = [
    {
      id: 1,
      attempt_id: 7,
      seq: 1,
      event_type: 'tool_use',
      payload: { id: 't1', name: 'Bash', input: 'cargo build' },
      created_at: '2026-08-19T10:00:00.000Z',
    },
    {
      id: 2,
      attempt_id: 7,
      seq: 2,
      event_type: 'tool_result',
      payload: { tool_use_id: 't1', content: 'compiled' },
      created_at: '2026-08-19T10:00:15.000Z',
    },
  ] as never;

  it('times a call whose result the adapter folded away, instead of "unfinished"', () => {
    const adapted = toDisplayJob(apiJob, { events: apiEvents });

    const [timing] = toolTimings(adapted.events);

    expect(timing.tool).toBe('Bash');
    expect(timing.ms).toBe(15_000);

    show(adapted.events);

    expect(screen.getByText('15s')).toBeInTheDocument();
    expect(screen.queryByText('unfinished')).toBeNull();
  });
});

describe('what the spans say of each call and process', () => {
  const apiJob = jobRow({
    id: 'ajob_1',
    repo: 'o/r',
    task_prompt: 'build it',
    runtime: 'claude-code',
    model: 'glm-4.6',
    state: 'succeeded',
    cancel_requested: false,
    current_attempt_id: 7,
    published_pr_url: null,
    detail: null,
    created_at: '2026-08-19T10:00:00.000Z',
    updated_at: '2026-08-19T10:01:00.000Z',
  });

  const apiEvents = [
    {
      id: 1,
      attempt_id: 7,
      seq: 1,
      event_type: 'tool_use',
      payload: { id: 'long', name: 'Bash', input: 'cargo build' },
      created_at: '2026-08-19T10:00:00.000Z',
    },
    {
      id: 2,
      attempt_id: 7,
      seq: 2,
      event_type: 'tool_result',
      payload: { tool_use_id: 'long', content: 'compiled' },
      created_at: '2026-08-19T10:00:09.500Z',
    },
    {
      id: 3,
      attempt_id: 7,
      seq: 3,
      event_type: 'tool_use',
      payload: { id: 'short', name: 'Read', input: 'src/main.rs' },
      created_at: '2026-08-19T10:00:10.000Z',
    },
    {
      id: 4,
      attempt_id: 7,
      seq: 4,
      event_type: 'tool_result',
      payload: { tool_use_id: 'short', content: 'fn main' },
      created_at: '2026-08-19T10:00:10.035Z',
    },
  ] as never;

  const EVENTS = toDisplayJob(apiJob, { events: apiEvents }).events;
  const STARTED_AT = '2026-08-19T10:00:00.000Z';

  const LONG = span(1, 'tool', {
    name: 'Bash',
    duration_ms: 9_500,
    facts: { call_id: 'long', cpu_usec: 4_400_000, mem_peak_bytes: 283_115_520 },
  });
  const SHORT = span(2, 'tool', { name: 'Read', duration_ms: 35, facts: { call_id: 'short' } });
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

  it('renders and ranks the measured duration instead of the wider event window', () => {
    show(EVENTS, measured([{ ...LONG, clock: 'exact', duration_ms: 10 }, SHORT]));

    expect(screen.getByText('10ms')).toBeInTheDocument();
    expect(screen.queryByText('9.5s')).toBeNull();
    expect(screen.getByText(/Longest call:/)).toHaveTextContent('Read · 35ms');
    // Only the duration that was not directly measured is approximate.
    expect(rowOf('cargo build').queryByTitle('Approximate duration')).toBeNull();
    expect(rowOf('src/main.rs').getByTitle('Approximate duration')).toHaveTextContent('35ms');
  });

  it('times a call that returned after its span was read by its records', () => {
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

  it('gives each use of a repeated tool id the next span, and never one span twice', () => {
    const use = (detail: string): AgentEvent => ({
      kind: 'tool_use',
      tool: 'Bash',
      detail,
      id: 'repeated',
      durationMs: 200,
    });
    const timed = (no: number, duration_ms: number) =>
      span(no, 'tool', { clock: 'exact', duration_ms, facts: { call_id: 'repeated' } });
    show(
      [use('first use'), use('second use'), use('third use')],
      measured([timed(1, 10), timed(2, 20)]),
    );

    expect(rowOf('first use').getByText('10ms')).toBeInTheDocument();
    expect(rowOf('second use').getByText('20ms')).toBeInTheDocument();
    expect(rowOf('third use').getByTitle('Approximate duration')).toHaveTextContent('200ms');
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
      state: 'left',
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
