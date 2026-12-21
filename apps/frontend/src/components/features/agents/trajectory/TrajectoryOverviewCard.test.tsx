// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentTrajectoryTimings, type AgentJobApi } from '@/lib/api/agents';
import type { AgentThreadEventApi } from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { OVERVIEW_EXPANDED_STORAGE_KEY } from './overviewPreference';
import type { StepFilter } from './trajectoryNavigation';
import { TrajectoryView } from './TrajectoryView';
import { buildTrajectorySteps } from './trajectorySteps';

vi.mock('@/lib/api/agents', () => ({
  AGENT_TRAJECTORY_TIMING_BATCH_SIZE: 100,
  getAgentTrajectoryTimings: vi.fn(),
}));

beforeEach(() => {
  vi.mocked(getAgentTrajectoryTimings)
    .mockReset()
    .mockRejectedValue(new APIError('UNKNOWN_ERROR', 'Not found', 405));
});

afterEach(() => {
  cleanup();
  localStorage.clear();
});

function event(over: Partial<AgentThreadEventApi> & { id: number }): AgentThreadEventApi {
  return {
    attempt_id: 1,
    seq: over.id,
    event_type: 'message',
    payload: {},
    created_at: '2026-08-19T10:00:00.000Z',
    job_id: 'job-1',
    turn_no: 1,
    ...over,
  } as AgentThreadEventApi;
}

const EVENTS = [
  event({
    id: 1,
    event_type: 'tool_use',
    payload: { id: 't1', name: 'Bash', input: { command: 'cargo build' } },
  }),
  event({
    id: 2,
    event_type: 'tool_result',
    payload: { tool_use_id: 't1', content: 'Compiling' },
    created_at: '2026-08-19T10:00:15.000Z',
  }),
  event({ id: 3, payload: { text: 'the build passes' }, created_at: '2026-08-19T10:01:00.000Z' }),
];

const JOB = {
  id: 'job-1',
  turn_no: 1,
  state: 'succeeded',
  telemetry_attempt_id: 1,
  duration_ms: 106_000,
  attempt_telemetry: [
    {
      attempt_id: 1,
      attempt_no: 1,
      duration_ms: 106_000,
      continuity_mode: null,
      context_status: null,
    },
  ],
  resources: {
    tool_time_ms: 16_000,
    tool_calls: [{ tool_use_id: 't1', timing_source: 'exact', duration_ms: 16_000 }],
  },
} as unknown as AgentJobApi;

const STEPS = buildTrajectorySteps(EVENTS);

/** The view with the filter chip held as the page holds it. */
function Harness() {
  const [filter, setFilter] = useState<StepFilter | null>(null);
  return (
    <TrajectoryView
      events={EVENTS}
      steps={STEPS}
      jobs={[JOB]}
      query=""
      onQueryChange={vi.fn()}
      filter={filter}
      onFilterChange={setFilter}
      selectedKey={null}
      onSelectStep={vi.fn()}
      onOpenRun={vi.fn()}
    />
  );
}

function renderView() {
  return render(<Harness />);
}

function strip(): HTMLElement {
  return screen.getByTestId('trajectory-overview-strip');
}

describe('the execution overview strip', () => {
  it('starts folded to one line with the picture and the numbers of the card', () => {
    renderView();

    const toggle = screen.getByRole('button', { name: 'Execution overview' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByRole('heading', { name: 'Execution overview' })).toContainElement(toggle);
    // No lanes or time breakdown while folded.
    expect(screen.queryByRole('group', { name: /execution overview;/i })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Time breakdown' })).toBeNull();
    expect(strip().querySelector('[data-overview-mini] span')).not.toBeNull();
    // The same numbers as the card, named for screen readers.
    expect(within(strip()).getByText('Recorded execution')).toHaveClass('sr-only');
    expect(within(strip()).getByText('1m 46s')).toBeInTheDocument();
    expect(within(strip()).getByText('16s')).toBeInTheDocument();
    expect(within(strip()).getByText('1m 30s')).toBeInTheDocument();
    expect(within(strip()).getByText('2 steps')).toBeInTheDocument();
  });

  it('says on hover what each number counts, as the opened card does', () => {
    renderView();

    const tip = (label: string) =>
      within(strip()).getByText(label).parentElement!.getAttribute('title');
    expect(tip('Recorded execution')).toMatch(/^Recorded execution: 1m 46s\nFrom each run’s start/);
    expect(tip('Using tools')).toMatch(/^Using tools: 16s\n.*Context’s Tool runs times the same/);
    expect(tip('Other work')).toMatch(/^Other work: 1m 30s\nRecorded execution minus/);
  });

  it('opens on its button, remembers that, and gives focus to the button that folds it', () => {
    renderView();

    fireEvent.click(screen.getByRole('button', { name: 'Execution overview' }));

    const fold = screen.getByRole('button', { name: 'Execution overview' });
    expect(fold).toHaveAttribute('aria-expanded', 'true');
    expect(fold).toHaveFocus();
    expect(document.getElementById(fold.getAttribute('aria-controls')!)).not.toBeNull();
    expect(screen.getByRole('group', { name: /execution overview;/i })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Time breakdown' })).toBeInTheDocument();
    expect(localStorage.getItem(OVERVIEW_EXPANDED_STORAGE_KEY)).toBe('1');

    // A later visit finds it open.
    cleanup();
    renderView();
    expect(screen.getByRole('button', { name: 'Execution overview' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );

    fireEvent.click(screen.getByRole('button', { name: 'Execution overview' }));
    expect(strip()).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Execution overview' })).toHaveFocus();
    expect(localStorage.getItem(OVERVIEW_EXPANDED_STORAGE_KEY)).toBe('0');
  });

  it('opens when its picture is clicked', () => {
    renderView();

    fireEvent.click(strip().querySelector('[data-overview-mini]')!);

    expect(screen.getByRole('button', { name: 'Execution overview' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });
});

describe('the lane names of the open overview', () => {
  /** The list's chip for a filter, above the steps. */
  const chip = (filter: StepFilter) =>
    document.querySelector<HTMLElement>(`[data-step-filter="${filter}"]`)!;
  /** The open card's lane name that applies the same chip. */
  const lane = (name: string) =>
    screen
      .getAllByRole('button', { name: new RegExp(`^${name}`) })
      .find((button) => !button.hasAttribute('data-step-filter'))!;

  it('apply the Tools and Model chips, which stay on while the overview is folded', () => {
    localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, '1');
    renderView();

    fireEvent.click(lane('Tools'));
    expect(chip('tools')).toHaveAttribute('aria-pressed', 'true');
    expect(lane('Tools')).toHaveAttribute('aria-pressed', 'true');
    expect(document.querySelectorAll('[data-step-key]')).toHaveLength(1);

    // Folded, the chip and the filtered list stay as they were.
    fireEvent.click(screen.getByRole('button', { name: 'Execution overview' }));
    expect(strip()).toBeInTheDocument();
    expect(chip('tools')).toHaveAttribute('aria-pressed', 'true');
    expect(document.querySelectorAll('[data-step-key]')).toHaveLength(1);

    // Open again, the lane says its chip is on, and the other lane switches it.
    fireEvent.click(screen.getByRole('button', { name: 'Execution overview' }));
    expect(lane('Tools')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(lane('Model'));
    expect(chip('model')).toHaveAttribute('aria-pressed', 'true');
    expect(chip('tools')).toHaveAttribute('aria-pressed', 'false');
  });
});

describe('the open overview in Time', () => {
  beforeEach(() => {
    localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, '1');
  });

  it('draws the model request as a bar beside the call, on an axis of elapsed time', () => {
    renderView();
    fireEvent.click(screen.getByRole('button', { name: 'Time' }));

    const reply = screen.getByRole('button', { name: 'Assistant message (assistant, step 2)' });
    expect(reply).toHaveAttribute('data-recorded-width', 'true');
    expect(reply).toHaveAttribute('title', 'Assistant message (assistant) · ≈ 45s');
    const ticks = [...document.querySelectorAll('[data-axis-tick]')].map((tick) =>
      tick.getAttribute('data-axis-tick'),
    );
    expect(ticks).toEqual(['0', '15s', '30s', '45s', '1m']);
  });

  it('compresses gaps only when asked, and offers that only in Time', () => {
    renderView();
    expect(screen.queryByRole('button', { name: 'Compress gaps' })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Time' }));
    const compress = screen.getByRole('button', { name: 'Compress gaps' });
    expect(compress).toHaveAttribute('aria-pressed', 'false');

    fireEvent.click(compress);

    expect(compress).toHaveAttribute('aria-pressed', 'true');
    // This run has no idle gap: the model's time is its bar, so nothing is cut.
    expect(document.querySelector('[data-timeline-break]')).toBeNull();
  });
});
