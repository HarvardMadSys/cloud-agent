// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { answer, attemptLog, call, text, thinking } from '@/test/trajectories';
import { Harness } from '@/test/trajectoryHarness';
import { ConversationMetricsProvider } from '../job-detail/conversationMetrics';
import { OVERVIEW_EXPANDED_STORAGE_KEY } from './overviewPreference';
import type { StepFilter } from './trajectoryNavigation';

afterEach(() => {
  cleanup();
  localStorage.clear();
});

const at = (second: number) => new Date(Date.UTC(2026, 7, 19, 10, 0, second)).toISOString();

const BUILD: Parameters<typeof attemptLog>[0] = [
  call('Bash', { command: 'cargo build' }, 'Compiling', {
    started_at: at(0),
    duration_ms: 15_000,
  }),
  text('the build passes', { started_at: at(58), duration_ms: 2_000 }),
];

const JOB = jobRow({
  id: 'ajob_1',
  turn_no: 1,
  state: 'succeeded',
  telemetry_attempt_id: 1,
  duration_ms: 106_000,
});

/** The view beside the conversation's times. The build's attempt took 106s, 16s of it in tools. */
function View({ spans = BUILD, jobs = [JOB] }: { spans?: typeof BUILD; jobs?: AgentJobApi[] }) {
  const attempts = [
    attemptLog(spans, { duration_ms: 106_000, tool_time_ms: 16_000, tool_timing_exact: true }),
  ];
  return (
    <ConversationMetricsProvider
      jobs={jobs}
      trajectory={withRead(NO_TRAJECTORY, attempts)}
      getSteps={() => []}
    >
      <Harness attempts={attempts} rows={[]} jobs={jobs} />
    </ConversationMetricsProvider>
  );
}

function renderView() {
  return render(<View />);
}

function strip(): HTMLElement {
  return screen.getByTestId('trajectory-overview-strip');
}

describe('the execution overview strip', () => {
  it('starts folded to one line with the picture, Elapsed and the step count', () => {
    renderView();

    const toggle = screen.getByRole('button', { name: 'Execution overview' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByRole('heading', { name: 'Execution overview' })).toContainElement(toggle);
    expect(screen.queryByRole('group', { name: /execution overview;/i })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Time breakdown' })).toBeNull();
    expect(strip().querySelector('[data-overview-mini] span')).not.toBeNull();
    expect(within(strip()).getByText('Elapsed')).toHaveClass('sr-only');
    expect(within(strip()).getByText('1m 46s')).toBeInTheDocument();
    expect(within(strip()).queryByText('16s')).not.toBeInTheDocument();
    expect(within(strip()).queryByText('1m 30s')).not.toBeInTheDocument();
    expect(within(strip()).getByText('2 steps')).toBeInTheDocument();
  });

  it('names Elapsed’s parts and what it counts on hover', () => {
    renderView();

    const elapsed = within(strip()).getByText('Elapsed').parentElement!;
    expect(elapsed.getAttribute('title')).toBe(
      'Elapsed: 1m 46s\nUsing tools 16s · Other work 1m 30s\n' +
        'From each run’s start to its end, summed over the runs. ' +
        'The Trajectory, Context and the status line on the composer all show this number.',
    );
  });

  it('says on hover that the total leaves out an attempt with no recorded time', () => {
    const untimed = {
      ...JOB,
      id: 'ajob_2',
      turn_no: 2,
      telemetry_attempt_id: null,
      duration_ms: null,
    };
    const { rerender } = render(<View jobs={[JOB, untimed]} />);

    const elapsed = () => within(strip()).getByText('Elapsed').parentElement!;
    const lines = () => elapsed().getAttribute('title')!.split('\n');
    expect(lines()[1]).toMatch(/^This total leaves out runs/);
    expect(elapsed()).toHaveTextContent('1m 46s');
    expect(lines()[2]).toBe('Using tools 16s · Other work —');
    expect(lines()[3]).toBe('— means not available: some attempt has no usable time for it.');

    rerender(<View jobs={[untimed]} />);
    expect(lines()[0]).toBe('Elapsed: —');
    expect(lines()[1]).toBe('Not available: no loaded run has a recorded time.');
    expect(elapsed().getAttribute('title')).not.toMatch(/leaves out runs/);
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
  const chip = (filter: StepFilter) =>
    document.querySelector<HTMLElement>(`[data-step-filter="${filter}"]`)!;
  const lane = (name: string) =>
    screen
      .getAllByRole('button', { name: new RegExp(`^${name}`) })
      .find((button) => !button.hasAttribute('data-step-filter'))!;

  it('apply their lane’s chips, which stay on while the overview is folded', () => {
    localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, '1');
    renderView();

    fireEvent.click(lane('Tools'));
    expect(chip('tools')).toHaveAttribute('aria-pressed', 'true');
    expect(lane('Tools')).toHaveAttribute('aria-pressed', 'true');
    expect(document.querySelectorAll('[data-step-key]:not([data-context-row])')).toHaveLength(1);

    fireEvent.click(screen.getByRole('button', { name: 'Execution overview' }));
    expect(strip()).toBeInTheDocument();
    expect(chip('tools')).toHaveAttribute('aria-pressed', 'true');
    expect(document.querySelectorAll('[data-step-key]:not([data-context-row])')).toHaveLength(1);

    fireEvent.click(screen.getByRole('button', { name: 'Execution overview' }));
    expect(lane('Tools')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(lane('Assistant'));
    expect(chip('model')).toHaveAttribute('aria-pressed', 'true');
    expect(chip('tools')).toHaveAttribute('aria-pressed', 'false');
  });
});

describe('the open overview in Time', () => {
  beforeEach(() => {
    localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, '1');
  });

  it('says on a mark that its start is not recorded', () => {
    const [opened, ...said] = answer(1, [thinking('plan'), text('done', { started_at: at(4) })]);
    const spans = [{ ...opened, started_at: at(0) }, ...said];
    render(<View spans={spans} />);
    fireEvent.click(screen.getByRole('button', { name: 'Time' }));

    const reply = screen.getByRole('button', { name: /^Assistant message/ });
    expect(reply.getAttribute('title')).toMatch(/ · \S+\nIts start or its end is not recorded\.$/);
  });

  it('draws the model request as a bar beside the call, on an axis of elapsed time', () => {
    renderView();
    fireEvent.click(screen.getByRole('button', { name: 'Time' }));

    const reply = screen.getByRole('button', { name: 'Assistant message (assistant, step 2)' });
    expect(reply).toHaveAttribute('data-recorded-width', 'true');
    expect(reply).toHaveAttribute('title', 'Assistant message (assistant) · 45s');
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
