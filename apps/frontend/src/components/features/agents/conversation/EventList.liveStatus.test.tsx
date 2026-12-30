// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { RUNNING_JOB } from '@/test/agentJobs';
import { stepRow, stepToggle } from '@/test/chatSteps';
import { attemptLog, call, happened, text, thinking, told } from '@/test/trajectories';
import { toDisplayJob } from '../adapt/jobAdapter';
import type { RunState } from '../runState';
import { EventList } from './ChatMessages';
import type { TranscriptPresentation } from './transcriptPresentation';

// While a turn runs, what its agent does now is said once: by the running call's row, by Compact's
// line, or by a line at the end.

const at = (seconds: number) => `2026-12-22T10:00:${String(seconds).padStart(2, '0')}Z`;
type Told = ReturnType<typeof told>;

const READY = happened('workspace_preparing', {}, { started_at: at(1), duration_ms: 0 });
const STARTED = happened('turn_started', {}, { started_at: at(2) });
/** The call that `running` is, with what its end says of it. */
const TESTS = call('Bash', { command: 'npm test' }, null, { state: 'open', started_at: at(3) });
const TESTED = { ...TESTS, output: '7 passed', state: 'done', duration_ms: 1000 } as const;
const SAID = text('The tests pass.', { started_at: at(5) });
const RUNNING = [READY, STARTED, TESTS];
const ANSWERED = [READY, STARTED, TESTED];

function list(
  spans: Told[],
  presentation: TranscriptPresentation,
  { live = true, run }: { live?: boolean; run?: RunState } = {},
) {
  const trajectory = withRead(NO_TRAJECTORY, [attemptLog(spans, { status: 'running' })]);
  const job = toDisplayJob(RUNNING_JOB, { trajectory });
  return (
    <EventList
      events={job.events}
      jobId={job.id}
      presentation={presentation}
      live={live}
      running={{ job, run }}
    />
  );
}

const status = () => screen.getByRole('status', { name: 'Agent status' });
const onlyReadOut = (element: HTMLElement) => element.closest('.sr-only') !== null;
/** A new activity is said once the one before it was up long enough to read. */
const readable = () => act(() => vi.advanceTimersByTime(5000));

beforeEach(() => {
  vi.useFakeTimers({ now: Date.parse(at(9)) });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('what a running agent does now', () => {
  it.each(['standard', 'detailed'] as const)(
    'is said by the running call’s row in %s, and only read out beside it',
    (presentation) => {
      const { rerender } = render(list(RUNNING, presentation));
      const row = stepRow('Run npm test');
      expect(within(row).getByRole('timer', { hidden: true })).toHaveTextContent('6s');
      expect(screen.getAllByRole('timer', { hidden: true })).toHaveLength(1);
      expect(onlyReadOut(status())).toBe(true);
      expect(status()).toHaveTextContent('Running npm test');
      const region = status();

      // The call ended, so the end of the transcript says what comes next.
      rerender(list(ANSWERED, presentation));
      readable();
      expect(stepToggle('Run npm test')).toHaveTextContent('7 passed');
      expect(onlyReadOut(status())).toBe(false);
      expect(status()).toHaveTextContent('Thinking…');
      // A live region that is new to the page is not read out.
      expect(status()).toBe(region);
      expect(stepRow('Run npm test')).toBe(row);
      expect(row).not.toContainElement(screen.getByRole('timer', { hidden: true }));
    },
  );

  it('is said by the line itself in Compact, until something comes after it', () => {
    const { rerender } = render(list(RUNNING, 'compact'));
    const line = () => document.querySelector<HTMLElement>('[data-work-stretch]')!;
    expect(line()).toHaveTextContent('Run npm test');
    expect(onlyReadOut(status())).toBe(true);
    expect(screen.getAllByRole('timer', { hidden: true })).toHaveLength(1);

    rerender(list(ANSWERED, 'compact'));
    readable();
    expect(line()).toHaveTextContent('Thinking, after 1 step');
    expect(onlyReadOut(status())).toBe(true);
    expect(screen.getAllByRole('timer', { hidden: true })).toHaveLength(1);

    rerender(list([...ANSWERED, SAID], 'compact'));
    readable();
    expect(screen.getByRole('button', { name: '1 step' })).toBeVisible();
    expect(line()).not.toHaveTextContent('Thinking…');
    expect(onlyReadOut(status())).toBe(false);
  });

  it('is said by a subagent’s row while one of its calls runs', () => {
    const log = [
      call('Agent', { description: 'Review it' }, null, { state: 'open', started_at: at(3) }),
      call('Read', { file_path: 'a.ts' }, null, { state: 'open', started_at: at(4), agent: 3 }),
    ];
    render(list([READY, STARTED, ...log], 'standard'));
    // The subagent's time, and that of the call it waits for.
    const timers = screen.getAllByRole('timer', { hidden: true });
    expect(timers).toHaveLength(2);
    for (const timer of timers) expect(stepToggle('Review it')).toContainElement(timer);
    expect(onlyReadOut(status())).toBe(true);
  });

  it.each(['standard', 'detailed'] as const)(
    'is said once in %s while the agent reasons without text',
    (presentation) => {
      const reasoning = thinking('', { started_at: at(5) });
      render(list([...ANSWERED, reasoning], presentation));
      expect(onlyReadOut(status())).toBe(false);
      expect(screen.queryByLabelText('Agent reasoning')).not.toBeInTheDocument();
    },
  );

  it('is said at the end while the running call draws no row', () => {
    const todos = { todos: [{ content: 'Review', status: 'pending' }] };
    const log = [call('TodoWrite', todos, null, { state: 'open', started_at: at(3) })];
    render(list([READY, STARTED, ...log], 'standard'));
    expect(onlyReadOut(status())).toBe(false);
    expect(screen.getAllByRole('timer', { hidden: true })).toHaveLength(1);
  });

  it.each(['compact', 'standard', 'detailed'] as const)(
    'is left to the row of a setup or a request being retried in %s',
    (presentation) => {
      const setup = { ...READY, state: 'open', duration_ms: null } as const;
      const { unmount } = render(list([setup], presentation, { run: 'settingUp' }));
      const words = screen.getAllByText('Setting up sandbox…');
      expect(words.filter((element) => !onlyReadOut(element))).toHaveLength(1);
      expect(onlyReadOut(status())).toBe(true);
      unmount();

      const retry = happened('api_retry', { attempt: 2, max_retries: 9 }, { started_at: at(5) });
      const { rerender } = render(list([...ANSWERED, retry], presentation));
      expect(screen.getByText(/Retrying \(2 of 9\)/)).toBeVisible();
      expect(status()).toHaveTextContent(/^$/);

      // Over, the retry no longer says what the run waits for.
      rerender(list([...ANSWERED, retry, SAID], presentation));
      expect(onlyReadOut(status())).toBe(false);
    },
  );

  it.each(['compact', 'standard', 'detailed'] as const)(
    'is not said in %s of a turn that is not live',
    (presentation) => {
      render(list(RUNNING, presentation, { live: false }));
      expect(screen.queryByRole('status', { name: 'Agent status' })).not.toBeInTheDocument();
    },
  );
});
