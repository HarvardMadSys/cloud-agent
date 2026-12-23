// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
// No user-event dependency in this repo; fireEvent is the house click.
import { afterEach, describe, expect, it } from 'vitest';

import { toDisplayJob } from '../adapt/jobAdapter';
import { toTurnResources } from '../adapt/resources';
import type { AgentEvent, AgentJob, TurnResources } from '../types';
import { jobRow } from '@/test/agentJobs';
import { AttemptMeasurements } from './AttemptMeasurements';
import { toolTimings } from './toolTimings';

afterEach(cleanup);

/** An attempt's events and time, with what the host measured of it. */
type MeasuredJob = Pick<AgentJob, 'events' | 'durationMs'> & { resources?: TurnResources };

function Measured({ job: { events, durationMs, resources } }: { job: MeasuredJob }) {
  return <AttemptMeasurements timings={toolTimings(events)} {...{ durationMs, resources }} />;
}

const RESOURCES: TurnResources = {
  cpuUsec: 18_200_000,
  memPeakBytes: 1_288_490_188,
  netRxBytes: 35_651_584,
  netTxBytes: 2_097_152,
  coverage: 1,
  toolTimeMs: null,
  toolCalls: [],
  toolCallsTruncated: false,
};

function job(overrides: Partial<MeasuredJob> = {}): MeasuredJob {
  return { events: [], ...overrides };
}

describe('AttemptMeasurements', () => {
  it('renders nothing at all when there is nothing honest to say', () => {
    const { container, rerender } = render(<Measured job={job()} />);
    expect(container).toBeEmptyDOMElement();
    rerender(
      <Measured
        job={job({
          resources: toTurnResources({
            sampler_version: 'shared-member-v1',
            process_observer: 'kata-guest-ebpf-v1',
            process_observation_complete: true,
            processes: [],
          } as never),
        })}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('reveals a full tool detail and labels its timing as approximate', () => {
    const fullDetail =
      'git -C /workspace/repositories/freeinference-cloud-agent status --short --branch';
    const withTools = job({
      events: [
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
      ],
    });
    render(<Measured job={withTools} />);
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
      payload: { id: 't1', name: 'Bash', detail: 'cargo build' },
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

    render(<Measured job={adapted} />);

    expect(screen.getByText('15s')).toBeInTheDocument();
    expect(screen.queryByText('unfinished')).toBeNull();
  });
});

describe('per-call resources, through both real adapters', () => {
  // Events go through `toDisplayJob` and resources through `toTurnResources`, where a field can be
  // silently lost.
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
      payload: { id: 'long', name: 'Bash', detail: 'cargo build' },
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
      payload: { id: 'short', name: 'Read', detail: 'src/main.rs' },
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

  function withCalls(
    calls: unknown[],
    truncated = false,
    resourceOverrides: Record<string, unknown> = {},
  ) {
    const adapted = toDisplayJob(apiJob, { events: apiEvents });
    return {
      ...adapted,
      resources: toTurnResources({
        cpu_usec: 5_000_000,
        mem_peak_bytes: 40_000_000,
        mem_avg_bytes: null,
        io_read_bytes: null,
        io_write_bytes: null,
        net_rx_bytes: null,
        net_tx_bytes: null,
        sample_count: 12,
        coverage: 1,
        sampler_version: '2',
        tool_calls: calls,
        tool_calls_truncated: truncated,
        ...resourceOverrides,
      } as never),
    };
  }

  const measuredLongCall = {
    call_seq: 1,
    tool_use_id: 'long',
    tool_name: 'Bash',
    timing_source: 'message',
    duration_ms: 9_500,
    sample_count: 9,
    overlap_n: 1,
    measured_span_ms: 8_000,
    cpu_usec_exclusive: 4_400_000,
    cpu_usec_shared: null,
    mem_peak_exclusive_bytes: 283_115_520,
    mem_peak_shared_bytes: null,
  };

  const unmeasuredShortCall = {
    call_seq: 2,
    tool_use_id: 'short',
    tool_name: 'Read',
    timing_source: 'message',
    duration_ms: 35,
    sample_count: 0,
    overlap_n: 1,
    measured_span_ms: null,
    cpu_usec_exclusive: null,
    cpu_usec_shared: null,
    mem_peak_exclusive_bytes: null,
    mem_peak_shared_bytes: null,
  };

  const tinyProcess = {
    process_seq: 1,
    pid: 412,
    comm: 'tiny',
    executable: '/bin/tiny',
    started_offset_ms: 12,
    duration_ms: 1,
    exit_code: 0,
    observed_fork: true,
    observed_exec: true,
    observed_exit: true,
    tool_call_seqs: [1],
  };

  function processOnlyResources(resourceOverrides: Record<string, unknown> = {}) {
    return toTurnResources({
      cpu_usec: null,
      mem_peak_bytes: null,
      mem_avg_bytes: null,
      io_read_bytes: null,
      io_write_bytes: null,
      net_rx_bytes: null,
      net_tx_bytes: null,
      sample_count: 0,
      coverage: 0,
      sampler_version: 'shared-member-v1',
      tool_calls: [],
      tool_calls_truncated: false,
      process_observer: 'kata-guest-ebpf-v1',
      process_observation_complete: true,
      process_events_lost: 0,
      processes_truncated: false,
      processes: [],
      ...resourceOverrides,
    } as never);
  }

  function openTable(job: MeasuredJob) {
    render(<Measured job={job} />);
  }

  it('shows measured and unavailable resources, ranks calls and marks approximate timing', () => {
    openTable(withCalls([measuredLongCall, unmeasuredShortCall]));

    expect(screen.getByText('4.4s')).toBeInTheDocument();
    expect(screen.getByText('270MB')).toBeInTheDocument();
    // Nothing unmeasured is a measured 0.
    expect(screen.getAllByText('—')).toHaveLength(4);
    expect(screen.getAllByTitle('Not available').length).toBeGreaterThan(0);
    expect(screen.queryByText('0s')).toBeNull();
    expect(screen.queryByText('0B')).toBeNull();
    expect(screen.queryByTitle(/upper bound/)).toBeNull();
    expect(screen.getByText(/Longest call:/)).toBeInTheDocument();
    expect(screen.getAllByText('Bash').length).toBeGreaterThan(1);
    expect(screen.getAllByTitle('Approximate duration')).toHaveLength(2);
  });

  it('marks a call that shared its reading as an upper bound', () => {
    const shared = {
      ...measuredLongCall,
      overlap_n: 2,
      cpu_usec_exclusive: null,
      cpu_usec_shared: 4_400_000,
      mem_peak_exclusive_bytes: null,
      mem_peak_shared_bytes: 283_115_520,
    };
    openTable(withCalls([shared, unmeasuredShortCall]));

    expect(screen.getByText('4.4s')).toBeInTheDocument();
    expect(screen.getAllByTitle(/upper bound/)[0]).toBeInTheDocument();
  });

  it('renders and ranks the recorded duration instead of the wider event window', () => {
    const exactLong = { ...measuredLongCall, timing_source: 'exact', duration_ms: 10 };
    openTable(withCalls([exactLong, unmeasuredShortCall]));

    expect(screen.getByText('10ms')).toBeInTheDocument();
    expect(screen.queryByText('9.5s')).toBeNull();
    expect(screen.getByText(/Longest call:/)).toHaveTextContent('Read · 35ms');
    // Only the duration that was not directly measured is approximate.
    expect(
      within(screen.getByText('cargo build').closest('tr')!).queryByTitle('Approximate duration'),
    ).toBeNull();
    expect(
      within(screen.getByText('src/main.rs').closest('tr')!).getByTitle('Approximate duration'),
    ).toHaveTextContent('35ms');
  });

  it('says when the list is not every call the turn made', () => {
    openTable(
      withCalls([measuredLongCall, unmeasuredShortCall], true, {
        tool_time_ms: 9_535,
      }),
    );

    expect(screen.getByText(/more calls than are listed/)).toBeInTheDocument();
    expect(screen.queryByText('4.4s')).toBeNull();
    expect(screen.queryByText(/on other work/)).toBeNull();
  });

  it('says where the turn\u2019s time actually went', () => {
    const withSplit = withCalls([measuredLongCall, unmeasuredShortCall]);
    render(
      <Measured
        job={{
          ...withSplit,
          durationMs: 3_559_000,
          resources: { ...withSplit.resources!, toolTimeMs: 49_600 },
        }}
      />,
    );

    expect(screen.getByText(/on other work/)).toBeInTheDocument();
    expect(screen.getByText('49.6s')).toBeInTheDocument();
  });

  it('does not invent a split when the tool time was never measured', () => {
    const withSplit = withCalls([measuredLongCall]);
    render(<Measured job={{ ...withSplit, durationMs: 3_559_000 }} />);

    expect(screen.queryByText(/on other work/)).toBeNull();
  });

  it('never reuses one recorded row for two malformed duplicate tool ids', () => {
    const duplicateEvents: AgentEvent[] = [
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'first duplicate',
        id: 'duplicate',
        durationMs: 100,
      },
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'second duplicate',
        id: 'duplicate',
        durationMs: 200,
      },
    ];
    render(
      <Measured
        job={job({
          events: duplicateEvents,
          resources: {
            ...RESOURCES,
            toolCallsTruncated: true,
            toolCalls: [
              {
                toolUseId: 'duplicate',
                timingSource: 'exact',
                durationMs: 10,
                sampleCount: 0,
                cpuUsec: null,
                memPeakBytes: null,
                exclusive: false,
                processCount: 0,
                processCpuUsec: null,
                processMemPeakBytes: null,
                processResourcesPartial: false,
              },
            ],
          },
        })}
      />,
    );
    // One call id, recorded twice: the table lists both records, each with its own row.

    expect(
      within(screen.getByText('first duplicate').closest('tr')!).getByText('10ms'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByText('second duplicate').closest('tr')!).getByTitle(
        'Approximate duration',
      ),
    ).toBeInTheDocument();
  });

  it('renders dashes rather than nothing when no measurement was reported', () => {
    // Every turn recorded before this shipped, and every turn on a host whose
    // daemon could not be read.
    openTable(withCalls([]));

    expect(screen.getAllByText('—')).toHaveLength(6);
    expect(screen.getAllByTitle('Not available').length).toBeGreaterThan(0);
  });

  it('renders a sub-tick process delivered by the guest observer', () => {
    openTable(
      withCalls([{ ...measuredLongCall, process_count: 1 }, unmeasuredShortCall], false, {
        process_observer: 'kata-guest-ebpf-v1',
        process_observation_complete: true,
        process_events_lost: 0,
        processes_truncated: false,
        processes: [tinyProcess],
      }),
    );

    expect(screen.getByRole('columnheader', { name: 'Program' })).toBeInTheDocument();
    expect(screen.getByText('/bin/tiny')).toBeInTheDocument();
    expect(screen.getByText('+12ms')).toBeInTheDocument();
    expect(screen.queryByText(/Process data is incomplete/)).toBeNull();
  });

  it('does not present a lossy guest observation as a complete process census', () => {
    openTable(
      withCalls([{ ...measuredLongCall, process_count: 1 }, unmeasuredShortCall], false, {
        process_observer: 'kata-guest-ebpf-v1',
        process_observation_complete: false,
        process_events_lost: 2,
        processes_truncated: false,
        processes: [tinyProcess],
      }),
    );

    expect(screen.getByText(/Process data is incomplete/)).toBeInTheDocument();
    expect(screen.getByTitle(/At least this many processes/)).toHaveTextContent(/^1$/);
  });

  it('describes non-loss observer incompleteness without blaming the kernel ring', () => {
    render(
      <Measured
        job={job({
          resources: processOnlyResources({
            process_observation_complete: false,
            processes_truncated: true,
          }),
        })}
      />,
    );

    expect(screen.getByText(/Process data is incomplete/)).toBeInTheDocument();
  });

  it('shows loss explicitly even when no process row survived', () => {
    render(
      <Measured
        job={job({
          resources: processOnlyResources({
            // Even if a row claims completeness, explicit loss is authoritative
            // and the adapter must keep the UI conservative.
            process_observation_complete: true,
            process_events_lost: 1,
          }),
        })}
      />,
    );

    expect(screen.getByText(/Process data is incomplete/)).toBeInTheDocument();
    expect(screen.queryByText(/No processes were recorded/)).toBeNull();
  });

  const accountedProcess = {
    ...tinyProcess,
    executable: '/usr/bin/dd',
    cpu_usec: 15_000,
    mem_peak_bytes: 2_228_224,
    io_read_bytes: 0,
    io_write_bytes: 8_388_608,
    io_rchar_bytes: 8_390_683,
    io_wchar_bytes: 8_388_701,
  };

  it('shows what each guest process consumed at exit', () => {
    render(
      <Measured
        job={job({
          resources: processOnlyResources({ processes: [accountedProcess] }),
        })}
      />,
    );

    const row = screen.getByText('/usr/bin/dd').closest('tr')!;
    expect(within(row).getByText('15ms')).toBeInTheDocument();
    expect(within(row).getByText('2.1MB')).toBeInTheDocument();
    expect(within(row).getByText('r0B w8MB')).toBeInTheDocument();
    expect(screen.queryByText(/guest kernel/i)).toBeNull();
  });

  it('keeps process details reachable without a tool event, leaving a running process blank', () => {
    render(
      <Measured
        job={job({
          resources: processOnlyResources({
            processes: [
              { ...tinyProcess, duration_ms: null, exit_code: null, observed_exit: false },
            ],
          }),
        })}
      />,
    );

    expect(screen.getByRole('columnheader', { name: 'Program' })).toBeInTheDocument();
    expect(screen.queryByText('Processes')).toBeNull();
    const row = screen.getByText('/bin/tiny').closest('tr')!;
    expect(within(row).getByText('still running')).toBeInTheDocument();
    // CPU, peak RSS, I/O and exit code: four dashes, no zeros.
    expect(within(row).getAllByText('—')).toHaveLength(4);
  });

  it('charges a call too short for the sampler with what its own processes consumed', () => {
    openTable(
      withCalls(
        [
          measuredLongCall,
          {
            ...unmeasuredShortCall,
            process_count: 1,
            process_cpu_usec: 15_000,
            process_mem_peak_bytes: 2_228_224,
            process_io_read_bytes: 0,
            process_io_write_bytes: 8_388_608,
            process_resources_partial: false,
          },
        ],
        false,
        {
          process_observer: 'kata-guest-ebpf-v1',
          process_observation_complete: true,
          process_events_lost: 0,
          processes_truncated: false,
          processes: [{ ...accountedProcess, tool_call_seqs: [2] }],
        },
      ),
    );

    const shortRow = screen.getByText('Read').closest('tr')!;
    expect(within(shortRow).getByText('15ms')).toBeInTheDocument();
    expect(within(shortRow).getByText('2.1MB')).toBeInTheDocument();
    expect(within(shortRow).getAllByText('ᵖ')).toHaveLength(2);
    // The sampled call keeps its sampled numbers, unmarked.
    const longRow = screen.getByText('4.4s').closest('tr')!;
    expect(within(longRow).getByText('270MB')).toBeInTheDocument();
    expect(within(longRow).queryByText('ᵖ')).toBeNull();
    expect(within(shortRow).getAllByTitle(/Child processes only/)).toHaveLength(2);
  });

  it('marks a call whose processes were not all its own as a floor', () => {
    openTable(
      withCalls(
        [
          measuredLongCall,
          {
            ...unmeasuredShortCall,
            process_count: 2,
            process_cpu_usec: 15_000,
            process_mem_peak_bytes: null,
            process_io_read_bytes: null,
            process_io_write_bytes: null,
            process_resources_partial: true,
          },
        ],
        false,
        {
          process_observer: 'kata-guest-ebpf-v1',
          process_observation_complete: true,
          process_events_lost: 0,
          processes_truncated: false,
          processes: [{ ...accountedProcess, tool_call_seqs: [2] }],
        },
      ),
    );

    const shortRow = screen.getByText('Read').closest('tr')!;
    expect(within(shortRow).getByText('15ms')).toBeInTheDocument();
    expect(within(shortRow).getByTitle(/At least this much/)).toHaveTextContent('15ms');
  });

  it('treats every charged call as a floor when the census lost events', () => {
    // The adapter repeats the host's mark, so a wrong row can never present an exit-accounted
    // total beside a lossy census.
    openTable(
      withCalls(
        [
          measuredLongCall,
          {
            ...unmeasuredShortCall,
            process_count: 1,
            process_cpu_usec: 15_000,
            process_mem_peak_bytes: 2_228_224,
            process_resources_partial: false,
          },
        ],
        false,
        {
          process_observer: 'kata-guest-ebpf-v1',
          process_observation_complete: true,
          process_events_lost: 2,
          processes_truncated: false,
          processes: [{ ...accountedProcess, tool_call_seqs: [2] }],
        },
      ),
    );

    const shortRow = screen.getByText('Read').closest('tr')!;
    expect(within(shortRow).getByText('15ms')).toBeInTheDocument();
    expect(within(shortRow).getByText('2.1MB')).toBeInTheDocument();
  });

  it('never lets a truncated call list keep exit-accounted numbers', () => {
    openTable(
      withCalls(
        [
          measuredLongCall,
          {
            ...unmeasuredShortCall,
            process_count: 1,
            process_cpu_usec: 15_000,
            process_mem_peak_bytes: 2_228_224,
            process_resources_partial: false,
          },
        ],
        true,
        {
          process_observer: 'kata-guest-ebpf-v1',
          process_observation_complete: true,
          process_events_lost: 0,
          processes_truncated: false,
          processes: [{ ...accountedProcess, tool_call_seqs: [2] }],
        },
      ),
    );

    const shortRow = screen.getByText('Read').closest('tr')!;
    expect(within(shortRow).queryByText('15ms')).toBeNull();
    expect(within(shortRow).queryByText('ᵖ')).toBeNull();
  });
});
