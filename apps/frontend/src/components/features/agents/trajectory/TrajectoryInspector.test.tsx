// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getAgentAttemptTelemetry } from '@/lib/api/agents';
import type { AgentJobApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { jobRow } from '@/test/agentJobs';
import { event as storedEvent } from '@/test/storedEvents';

import { TrajectoryInspector } from './TrajectoryInspector';
import type { InspectorSelection, RunTab, StepTab } from './trajectoryInspectorTabs';
import type { StepFilter } from './trajectoryNavigation';
import { buildTrajectorySteps, type StoredEvent } from './trajectorySteps';
import type { AgentJob } from '../types';

vi.mock('@/lib/api/agents', () => ({
  getAgentAttemptTelemetry: vi.fn(),
  getAgentJobUsage: vi.fn(),
}));

beforeEach(() => {
  vi.mocked(getAgentAttemptTelemetry).mockReset();
  vi.mocked(getAgentAttemptTelemetry).mockResolvedValue({
    attempt_id: 1,
    attempt_no: 1,
    continuity_mode: null,
    context_status: null,
    started_at: null,
    duration_ms: null,
    resources: null,
  });
});

afterEach(cleanup);

const event = (over: Parameters<typeof storedEvent>[0]) => storedEvent({ turn_no: 7, ...over });

const CURRENT_JOB = {
  id: 'ajob_1',
  runtime: 'claude-code',
  model: 'qwen-test',
  turnNo: 7,
} as AgentJob;

function Harness({
  events,
  initial,
  query = '',
  onClearQuery = vi.fn(),
  filter = null,
  onClearFilter = vi.fn(),
  jobs = [],
}: {
  events: StoredEvent[];
  initial: InspectorSelection;
  query?: string;
  onClearQuery?: () => void;
  filter?: StepFilter | null;
  onClearFilter?: () => void;
  jobs?: AgentJobApi[];
}) {
  const [selection, setSelection] = useState<InspectorSelection>(initial);
  const steps = buildTrajectorySteps(events);
  return (
    <TrajectoryInspector
      selection={selection}
      steps={steps}
      events={events}
      jobs={jobs}
      currentJob={CURRENT_JOB}
      query={query}
      onClearQuery={onClearQuery}
      filter={filter}
      onClearFilter={onClearFilter}
      onSelectTab={(tab: StepTab | RunTab) =>
        setSelection((current) =>
          current.kind === 'step'
            ? { ...current, tab: tab as StepTab }
            : { ...current, tab: tab as RunTab },
        )
      }
      onSelectStep={(key) => setSelection({ kind: 'step', stepKey: key, tab: 'summary' })}
      onClose={vi.fn()}
      onOpenGitDiff={vi.fn()}
    />
  );
}

const ASSISTANT_WITH_TOOL = [
  event({
    id: 1,
    event_type: 'thinking',
    payload: { text: 'checking the tree', usage_id: 'msg_1', usage: { output_tokens: 120 } },
  }),
  event({
    id: 2,
    event_type: 'tool_use',
    payload: {
      id: 't1',
      name: 'Bash',
      input: { command: 'pytest -q' },
      usage_id: 'msg_1',
      usage: { output_tokens: 120 },
    },
    created_at: '2026-08-19T10:00:00.000Z',
  }),
  event({
    id: 3,
    event_type: 'tool_result',
    payload: { tool_use_id: 't1', content: '2 passed', exit_code: 0 },
    created_at: '2026-08-19T10:00:02.000Z',
  }),
  event({
    id: 4,
    payload: { text: 'the tests pass', usage_id: 'msg_1', usage: { output_tokens: 120 } },
  }),
];

function toolKeyOf(events: StoredEvent[]): string {
  const step = buildTrajectorySteps(events).find((candidate) => candidate.kind === 'tool');
  return step?.key ?? '';
}

/** One sandbox measurement of the fixture's call, as the attempt records it. */
function measuredCall(durationMs: number) {
  return {
    call_seq: 1,
    tool_use_id: 't1',
    tool_name: 'Bash',
    timing_source: 'exact',
    started_at: null,
    duration_ms: durationMs,
    sample_count: 0,
    overlap_n: 1,
    measured_span_ms: null,
    cpu_usec_exclusive: null,
    cpu_usec_shared: null,
    mem_peak_exclusive_bytes: null,
    mem_peak_shared_bytes: null,
    process_count: 0,
    process_cpu_usec: null,
    process_mem_peak_bytes: null,
    process_io_read_bytes: null,
    process_io_write_bytes: null,
    process_resources_partial: false,
  };
}

function attemptTelemetry(toolCalls: Array<ReturnType<typeof measuredCall>>) {
  return {
    attempt_id: 1,
    attempt_no: 1,
    continuity_mode: null,
    context_status: null,
    started_at: null,
    duration_ms: null,
    resources: {
      cpu_usec: null,
      mem_peak_bytes: null,
      mem_avg_bytes: null,
      io_read_bytes: null,
      io_write_bytes: null,
      net_rx_bytes: null,
      net_tx_bytes: null,
      sample_count: 0,
      coverage: 1,
      sampler_version: null,
      tool_time_ms: null,
      tool_calls: toolCalls,
      tool_calls_truncated: false,
      process_observer: null,
      process_observation_complete: false,
      process_events_lost: 0,
      processes_truncated: false,
      processes: [],
      turn_summary: null,
    },
  };
}

/** One call id stored twice in the same attempt, answered twice. */
const REUSED_CALL = [
  event({ id: 1, event_type: 'tool_use', payload: { id: 't1', name: 'Bash' } }),
  event({ id: 2, event_type: 'tool_result', payload: { tool_use_id: 't1', content: 'first' } }),
  event({ id: 3, event_type: 'tool_use', payload: { id: 't1', name: 'Bash' } }),
  event({ id: 4, event_type: 'tool_result', payload: { tool_use_id: 't1', content: 'second' } }),
];

describe('TrajectoryInspector', () => {
  it('gives an assistant message exactly Summary, Preview and Raw, with its recorded usage rather than the turn total', () => {
    render(
      <Harness
        events={ASSISTANT_WITH_TOOL}
        initial={{
          kind: 'step',
          stepKey: buildTrajectorySteps(ASSISTANT_WITH_TOOL)[0].key,
          tab: 'summary',
        }}
      />,
    );

    const tabs = screen.getAllByRole('tab').map((tab) => tab.textContent);
    expect(tabs).toEqual(['Summary', 'Preview', 'Raw']);
    expect(screen.getByText(/Assistant · Run 7 · Step 1/)).toBeInTheDocument();
    const tokens = screen.getByText('Output tokens').closest('div') as HTMLElement;
    expect(within(tokens).getByText('120')).toBeInTheDocument();
    expect(screen.getByText('msg_1')).toBeInTheDocument();
  });

  it('gives a tool call exactly Summary, Payload, Result and Timing, and jumps from each summary section to its tab', () => {
    const key = toolKeyOf(ASSISTANT_WITH_TOOL);
    render(
      <Harness
        events={ASSISTANT_WITH_TOOL}
        initial={{ kind: 'step', stepKey: key, tab: 'summary' }}
      />,
    );

    const tabs = screen.getAllByRole('tab').map((tab) => tab.textContent);
    expect(tabs).toEqual(['Summary', 'Payload', 'Result', 'Timing']);
    expect(screen.getByText(/Tool · Run 7/)).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Preview' })).toBeNull();
    expect(screen.queryByRole('tab', { name: 'Raw' })).toBeNull();
    expect(screen.getByText('Hierarchy')).toBeInTheDocument();
    expect(screen.getByText('Completed')).toBeInTheDocument();
    expect(screen.getByText(/pytest -q/)).toBeInTheDocument();
    expect(screen.queryByRole('heading', { level: 4, name: 'Payload' })).toBeNull();
    const resultSection = screen
      .getByRole('heading', { level: 4, name: 'Result' })
      .closest('section') as HTMLElement;

    fireEvent.click(within(resultSection).getByRole('button', { name: 'Open tab' }));

    expect(screen.getByRole('tab', { name: 'Result' })).toHaveAttribute('aria-selected', 'true');
  });

  it('previews the arguments of a call it does not read', () => {
    const events = [
      event({ id: 1, payload: { text: 'Searching.', usage_id: 'm1' } }),
      event({
        id: 2,
        event_type: 'tool_use',
        payload: { id: 't1', name: 'Grep', input: { pattern: 'TODO' }, usage_id: 'm1' },
      }),
    ];
    render(
      <Harness
        events={events}
        initial={{ kind: 'step', stepKey: toolKeyOf(events), tab: 'summary' }}
      />,
    );
    const payloadSection = screen
      .getByRole('heading', { level: 4, name: 'Payload' })
      .closest('section') as HTMLElement;
    expect(within(payloadSection).getByText(/TODO/)).toBeInTheDocument();
  });

  it('jumps from Hierarchy to the assistant message that issued the call', () => {
    const key = toolKeyOf(ASSISTANT_WITH_TOOL);
    render(
      <Harness
        events={ASSISTANT_WITH_TOOL}
        initial={{ kind: 'step', stepKey: key, tab: 'summary' }}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Assistant message ›' }));

    expect(screen.getByText(/Assistant · Run 7 · Step 1/)).toBeInTheDocument();
  });

  it('refuses to invent a hierarchy when no parent identity was recorded', () => {
    const events = [
      event({ id: 1, payload: { text: 'before' } }),
      event({
        id: 2,
        event_type: 'tool_use',
        payload: { id: 't9', name: 'Read', input: { file: 'a.ts' } },
      }),
    ];
    render(
      <Harness
        events={events}
        initial={{ kind: 'step', stepKey: toolKeyOf(events), tab: 'summary' }}
      />,
    );

    expect(screen.getByText('Hierarchy').nextElementSibling).toHaveTextContent('Not recorded');
    expect(screen.queryByRole('button', { name: 'Assistant message ›' })).toBeNull();
  });

  it('keeps the arguments preview when the reading leaves an argument out', () => {
    const events = [
      event({ id: 1, payload: { text: 'Testing.', usage_id: 'm1' } }),
      event({
        id: 2,
        event_type: 'tool_use',
        payload: {
          id: 't1',
          name: 'Bash',
          input: { command: 'pytest', timeout: 600000, run_in_background: true },
          usage_id: 'm1',
        },
      }),
    ];
    render(
      <Harness
        events={events}
        initial={{ kind: 'step', stepKey: toolKeyOf(events), tab: 'summary' }}
      />,
    );
    const payloadSection = screen
      .getByRole('heading', { level: 4, name: 'Payload' })
      .closest('section') as HTMLElement;
    expect(within(payloadSection).getByText(/run_in_background/)).toBeInTheDocument();
  });

  it('keeps the arguments preview for a task call it found no tasks in', () => {
    const events = [
      event({ id: 1, payload: { text: 'Planning.', usage_id: 'm1' } }),
      event({
        id: 2,
        event_type: 'tool_use',
        payload: { id: 't1', name: 'TodoWrite', input: { todos: 'not a list' }, usage_id: 'm1' },
      }),
    ];
    render(
      <Harness
        events={events}
        initial={{ kind: 'step', stepKey: toolKeyOf(events), tab: 'summary' }}
      />,
    );
    expect(screen.getByRole('heading', { level: 4, name: 'Payload' })).toBeInTheDocument();
  });

  it('has no Schema tab, since no call records the definition it was given', () => {
    const key = toolKeyOf(ASSISTANT_WITH_TOOL);
    render(
      <Harness
        events={ASSISTANT_WITH_TOOL}
        initial={{ kind: 'step', stepKey: key, tab: 'summary' }}
      />,
    );

    expect(screen.queryByRole('tab', { name: 'Schema' })).toBeNull();
    expect(screen.queryByText(/schema was not recorded/i)).toBeNull();
  });

  it('prefers the sandbox hooks when the attempt recorded exact timing', async () => {
    vi.mocked(getAgentAttemptTelemetry).mockResolvedValue(attemptTelemetry([measuredCall(350)]));
    const key = toolKeyOf(ASSISTANT_WITH_TOOL);
    render(
      <Harness
        events={ASSISTANT_WITH_TOOL}
        initial={{ kind: 'step', stepKey: key, tab: 'timing' }}
      />,
    );

    await waitFor(() => expect(screen.getByText('Tool execution hooks')).toBeInTheDocument());
    expect(screen.getByText('350ms')).toBeInTheDocument();
    // The step list shows the interval between the stored records, so the panel
    // names that one beside the sandbox's own measurement.
    expect(screen.getByText('Call to result', { selector: 'dt' }).nextSibling).toHaveTextContent(
      /^2s$/,
    );
  });

  it('measures a call only when the attempt recorded one measurement for it', async () => {
    vi.mocked(getAgentAttemptTelemetry).mockResolvedValue(
      attemptTelemetry([measuredCall(350), measuredCall(900)]),
    );
    const key = toolKeyOf(ASSISTANT_WITH_TOOL);
    render(
      <Harness
        events={ASSISTANT_WITH_TOOL}
        initial={{ kind: 'step', stepKey: key, tab: 'timing' }}
      />,
    );

    // Two readings for one call id name no single duration: the stored records' interval shows
    // instead.
    await waitFor(() => expect(getAgentAttemptTelemetry).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByText('Agent session timestamps')).toBeInTheDocument());
    expect(screen.getByText('Duration').nextElementSibling).toHaveTextContent('2s');
    expect(screen.queryByText('350ms')).not.toBeInTheDocument();
    expect(screen.queryByText('900ms')).not.toBeInTheDocument();
  });

  it('attributes no measurement to a call whose records disagree', async () => {
    vi.mocked(getAgentAttemptTelemetry).mockResolvedValue(attemptTelemetry([measuredCall(350)]));
    const key = toolKeyOf(REUSED_CALL);
    render(
      <Harness events={REUSED_CALL} initial={{ kind: 'step', stepKey: key, tab: 'timing' }} />,
    );

    // The projection claims no duration here, so the sandbox's cannot put one back.
    await waitFor(() => expect(getAgentAttemptTelemetry).toHaveBeenCalled());
    await waitFor(() => expect(screen.getAllByText('Not recorded').length).toBeGreaterThan(1));
    expect(screen.getByText('Duration').nextElementSibling).toHaveTextContent('Not recorded');
    expect(screen.queryByText('350ms')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'About Timing source' }));
    expect(screen.getByRole('dialog', { name: 'About Timing source' })).toHaveTextContent(
      /records for this call disagree/,
    );
  });

  it('keeps unrecorded assistant usage empty rather than zero', () => {
    const events = [event({ id: 1, payload: { text: 'no usage here' } })];
    const key = buildTrajectorySteps(events)[0].key;
    render(<Harness events={events} initial={{ kind: 'step', stepKey: key, tab: 'summary' }} />);

    expect(screen.getByText('Output tokens').nextElementSibling).toHaveTextContent('Not recorded');
    expect(screen.queryByText('Request timing')).not.toBeInTheDocument();
    expect(screen.queryByText('Reasoning tokens')).not.toBeInTheDocument();
    expect(screen.queryByText('Content tokens')).not.toBeInTheDocument();
  });

  it('marks a failed tool call and shows the exit code with its result', () => {
    const events = [
      event({
        id: 1,
        event_type: 'tool_use',
        payload: { id: 't1', name: 'Bash', input: 'pytest' },
      }),
      event({
        id: 2,
        event_type: 'tool_result',
        payload: { tool_use_id: 't1', content: '1 failed', exit_code: 1 },
      }),
    ];
    const key = toolKeyOf(events);
    render(<Harness events={events} initial={{ kind: 'step', stepKey: key, tab: 'summary' }} />);

    expect(screen.getByText('Failed')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'Result' }));

    expect(screen.getByText('1 failed')).toBeInTheDocument();
    expect(screen.getByText('Exit code')).toBeInTheDocument();
  });

  it('says an empty result is empty rather than missing', () => {
    const events = [
      event({ id: 1, event_type: 'tool_use', payload: { id: 't1', name: 'Bash', input: 'true' } }),
      event({ id: 2, event_type: 'tool_result', payload: { tool_use_id: 't1', content: '' } }),
    ];
    render(
      <Harness
        events={events}
        initial={{ kind: 'step', stepKey: toolKeyOf(events), tab: 'result' }}
      />,
    );

    expect(screen.getByText('Tool completed with no output.')).toBeInTheDocument();
  });

  it('reports a stored payload as truncated instead of implying it is whole', () => {
    const events = [
      event({
        id: 1,
        event_type: 'tool_result',
        payload: {
          tool_use_id: 't1',
          content: 'head',
          truncated: true,
          original_payload_bytes: 900000,
        },
      }),
    ];
    render(
      <Harness
        events={events}
        initial={{ kind: 'step', stepKey: toolKeyOf(events), tab: 'result' }}
      />,
    );

    expect(screen.getByText(/Truncated by the platform/)).toBeInTheDocument();
  });

  it('says when the current search hides the selected step', () => {
    const key = toolKeyOf(ASSISTANT_WITH_TOOL);
    const onClearQuery = vi.fn();
    render(
      <Harness
        events={ASSISTANT_WITH_TOOL}
        initial={{ kind: 'step', stepKey: key, tab: 'summary' }}
        query="nothing-matches-this"
        onClearQuery={onClearQuery}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Clear search' }));

    expect(onClearQuery).toHaveBeenCalled();
  });

  it('says when the list’s filter chip hides the selected step, and only then', () => {
    const key = toolKeyOf(ASSISTANT_WITH_TOOL);
    const onClearFilter = vi.fn();
    const view = render(
      <Harness
        events={ASSISTANT_WITH_TOOL}
        initial={{ kind: 'step', stepKey: key, tab: 'summary' }}
        filter="model"
        onClearFilter={onClearFilter}
      />,
    );

    expect(screen.getByRole('note')).toHaveTextContent(
      'This step does not match the Assistant filter. Show all steps',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Show all steps' }));
    expect(onClearFilter).toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Close details' })).toHaveFocus();

    view.unmount();
    render(
      <Harness
        events={ASSISTANT_WITH_TOOL}
        initial={{ kind: 'step', stepKey: key, tab: 'summary' }}
        filter="tools"
      />,
    );
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
  });

  function renderEventStep(jobs: AgentJobApi[] = []) {
    const events = [event({ id: 1, event_type: 'mystery', attempt_id: 48213, payload: { x: 1 } })];
    const key = buildTrajectorySteps(events)[0].key;
    render(
      <Harness
        events={events}
        initial={{ kind: 'step', stepKey: key, tab: 'summary' }}
        jobs={jobs}
      />,
    );
  }

  it('numbers the attempt that recorded an event within its turn', () => {
    renderEventStep([
      jobRow({
        id: 'ajob_1',
        attempt_telemetry: [
          {
            attempt_id: 48213,
            attempt_no: 1,
            continuity_mode: null,
            context_status: null,
            started_at: null,
            duration_ms: null,
          },
        ],
      }),
    ]);

    expect(screen.getByText('Attempt').nextElementSibling).toHaveTextContent(/^1$/);
    expect(screen.queryByText('48213')).not.toBeInTheDocument();
  });

  it('keeps unknown event types readable with a Summary and a Raw view, and calls the attempt by its id when the page has no number for it', () => {
    renderEventStep();

    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual(['Summary', 'Raw']);
    expect(screen.getByText(/Event · Run 7/)).toBeInTheDocument();
    expect(screen.getByText('Attempt ID').nextElementSibling).toHaveTextContent(/^48213$/);
    expect(screen.queryByText('Attempt')).not.toBeInTheDocument();
  });

  it('reads the harness a lifecycle event reported', () => {
    const events = [
      event({
        id: 1,
        event_type: 'lifecycle',
        payload: {
          phase: 'init',
          model: 'glm-5.1',
          runtime_version: '2.1.220',
          harness: {
            tools: ['Bash', 'Read', 'mcp__relay__search'],
            mcp_servers: [{ name: 'relay', status: 'connected' }],
            permission_mode: 'bypassPermissions',
          },
        },
      }),
    ];
    const key = buildTrajectorySteps(events)[0].key;
    render(<Harness events={events} initial={{ kind: 'step', stepKey: key, tab: 'summary' }} />);

    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
      'System prompt',
      'Tools',
    ]);
    expect(screen.getByRole('tab', { name: 'System prompt' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(screen.getByText('The runtime does not report its system prompt.')).toBeInTheDocument();
    expect(screen.getByText('2.1.220')).toBeInTheDocument();
    expect(screen.getByText('bypassPermissions')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'Tools' }));
    expect(screen.getByText('Bash')).toBeInTheDocument();
    expect(screen.getByText('mcp__relay__search')).toBeInTheDocument();
    expect(screen.getByText('connected')).toBeInTheDocument();
    const listed = 'About Names the CLI listed (3)';
    fireEvent.click(screen.getByRole('button', { name: listed }));
    expect(screen.getByRole('dialog', { name: listed })).toHaveTextContent(
      /does not report what each tool accepts/,
    );
  });

  it('says when the platform kept only part of the reported tool list', () => {
    const events = [
      event({
        id: 1,
        event_type: 'lifecycle',
        payload: { phase: 'init', harness: { tools: ['Bash'], tools_truncated: true } },
      }),
    ];
    const key = buildTrajectorySteps(events)[0].key;
    render(<Harness events={events} initial={{ kind: 'step', stepKey: key, tab: 'tools' }} />);

    expect(screen.getByText('Only the first 1 tool name was stored.')).toBeInTheDocument();
  });

  it('opens no harness view for a report the platform truncated to text', () => {
    const events = [
      event({
        id: 1,
        event_type: 'lifecycle',
        payload: { phase: 'init', harness: '{"tools": ["Bash"]}', truncated: true },
      }),
    ];
    const key = buildTrajectorySteps(events)[0].key;
    render(<Harness events={events} initial={{ kind: 'step', stepKey: key, tab: 'summary' }} />);

    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual(['Summary', 'Raw']);
    expect(screen.queryByText(/reported no system prompt/)).not.toBeInTheDocument();
  });

  it('says a session start that reported no harness is why the view is absent', () => {
    const events = [
      event({
        id: 1,
        event_type: 'lifecycle',
        payload: { phase: 'init', session_id: 'pi-a' },
      }),
    ];
    const key = buildTrajectorySteps(events)[0].key;
    render(<Harness events={events} initial={{ kind: 'step', stepKey: key, tab: 'summary' }} />);

    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual(['Summary', 'Raw']);
    expect(screen.getByText(/reported no system prompt or tool list/)).toBeInTheDocument();
  });
});

describe('TrajectoryInspector in Chinese', () => {
  // Loaded first: these tests read Chinese synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  afterEach(() => localStorage.clear());

  it('calls an attempt it has no number for by its id in Chinese', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const events = [event({ id: 1, event_type: 'mystery', attempt_id: 48213, payload: { x: 1 } })];
    render(
      <LocaleProvider>
        <Harness
          events={events}
          initial={{ kind: 'step', stepKey: buildTrajectorySteps(events)[0].key, tab: 'summary' }}
        />
      </LocaleProvider>,
    );

    expect(screen.getByText('尝试 ID').nextElementSibling).toHaveTextContent(/^48213$/);
    expect(screen.queryByText('运行')).not.toBeInTheDocument();
  });

  it('names a tool step, its tabs and its details in Chinese', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <Harness
          events={ASSISTANT_WITH_TOOL}
          initial={{ kind: 'step', stepKey: toolKeyOf(ASSISTANT_WITH_TOOL), tab: 'summary' }}
        />
      </LocaleProvider>,
    );

    const tabs = await screen.findByRole('tablist', { name: '步骤详情视图' });
    expect(
      within(tabs)
        .getAllByRole('tab')
        .map((tab) => tab.textContent),
    ).toEqual(['摘要', '载荷', '结果', '计时']);
    expect(screen.getByText(/^工具 · 第 7 次运行 · 第 \d+ 步$/)).toBeInTheDocument();
    expect(screen.getByText('状态')).toBeInTheDocument();
    expect(screen.getByText('已完成')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '关闭详情' })).toHaveAttribute(
      'title',
      '关闭详情（Esc）',
    );

    fireEvent.click(within(tabs).getByRole('tab', { name: '计时' }));
    expect(await screen.findByText('计时来源')).toBeInTheDocument();
    expect(screen.getByText('Agent 会话时间戳')).toBeInTheDocument();
  });

  it('names a subagent’s steps and the way back to its call in Chinese', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const events = [
      event({
        id: 1,
        event_type: 'tool_use',
        payload: { id: 'task_1', name: 'Agent', input: { description: 'Audit', prompt: 'Look.' } },
      }),
      event({ id: 2, payload: { text: 'Found dead code', parent_tool_use_id: 'task_1' } }),
      event({
        id: 3,
        event_type: 'tool_result',
        payload: { tool_use_id: 'task_1', content: 'Done' },
      }),
    ];
    render(
      <LocaleProvider>
        <Harness
          events={events}
          initial={{ kind: 'step', stepKey: toolKeyOf(events), tab: 'summary' }}
        />
      </LocaleProvider>,
    );

    const activity = (await screen.findByText('子 Agent 活动')).closest('section')!;
    fireEvent.click(within(activity).getByText('子 Agent 消息'));
    expect(await screen.findByRole('heading', { name: '子 Agent 消息' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Agent · 第 1 步' }));
    expect(await screen.findByRole('heading', { name: 'Agent' })).toBeInTheDocument();
  });

  it('names a call the records left unnamed, and an unpaired result, in Chinese', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const events = [
      event({ id: 1, event_type: 'tool_use', payload: { id: 't1', input: { x: 1 } } }),
      event({
        id: 2,
        event_type: 'tool_result',
        payload: { tool_use_id: 'lost', content: 'stray' },
      }),
    ];
    const [unnamed, unpaired] = buildTrajectorySteps(events);
    const { unmount } = render(
      <LocaleProvider>
        <Harness events={events} initial={{ kind: 'step', stepKey: unnamed.key, tab: 'timing' }} />
      </LocaleProvider>,
    );
    expect(await screen.findByRole('heading', { name: '工具' })).toBeInTheDocument();
    unmount();

    render(
      <LocaleProvider>
        <Harness events={events} initial={{ kind: 'step', stepKey: unpaired.key, tab: 'timing' }} />
      </LocaleProvider>,
    );
    expect(await screen.findByRole('heading', { name: '工具结果' })).toBeInTheDocument();
  });
});
