// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobEventApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { anchorCount, stepRow, stepToggle } from '@/test/chatSteps';
import { toDisplayJob } from '../adapt/jobAdapter';
import type { RunState } from '../runState';
import { EventList } from './ChatMessages';
import type { TranscriptPresentation } from './transcriptPresentation';

// While a turn runs, what its agent does now is said once: by the running call's row, by Compact's
// line, or by a line at the end.

const at = (seconds: number) => `2026-12-22T10:00:${String(seconds).padStart(2, '0')}Z`;
const event = (id: number, event_type: string, payload: object): AgentJobEventApi => ({
  id,
  attempt_id: 1,
  seq: id,
  event_type,
  payload: payload as Record<string, unknown>,
  created_at: at(id),
});

const READY = event(1, 'lifecycle', { phase: 'workspace_ready' });
const STARTED = event(2, 'lifecycle', { phase: 'turn_started' });
const TESTS = event(3, 'tool_use', { id: 'a', name: 'Bash', input: { command: 'npm test' } });
const TESTED = event(4, 'tool_result', { tool_use_id: 'a', content: '7 passed' });
const SAID = event(5, 'message', { text: 'The tests pass.' });
const RUNNING = [READY, STARTED, TESTS];

function list(
  log: AgentJobEventApi[],
  presentation: TranscriptPresentation,
  { live = true, run }: { live?: boolean; run?: RunState } = {},
) {
  const job = toDisplayJob(RUNNING_JOB, { events: log });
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
      rerender(list([...RUNNING, TESTED], presentation));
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

    rerender(list([...RUNNING, TESTED], 'compact'));
    readable();
    expect(line()).toHaveTextContent('Thinking, after 1 step');
    expect(onlyReadOut(status())).toBe(true);
    expect(screen.getAllByRole('timer', { hidden: true })).toHaveLength(1);

    rerender(list([...RUNNING, TESTED, SAID], 'compact'));
    readable();
    expect(screen.getByRole('button', { name: '1 step' })).toBeVisible();
    expect(line()).not.toHaveTextContent('Thinking…');
    expect(onlyReadOut(status())).toBe(false);
  });

  it('is said by a subagent’s row while one of its calls runs', () => {
    const log = [
      event(3, 'tool_use', { id: 's', name: 'Agent', input: { description: 'Review it' } }),
      event(4, 'tool_use', {
        id: 'n',
        name: 'Read',
        input: { file_path: 'a.ts' },
        parent_tool_use_id: 's',
      }),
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
      const thinking = event(5, 'thinking', { text: '' });
      render(list([...RUNNING, TESTED, thinking], presentation));
      expect(onlyReadOut(status())).toBe(false);
      expect(screen.queryByLabelText('Agent reasoning')).not.toBeInTheDocument();
      expect(anchorCount('ajob_1:e5')).toBe(1);
    },
  );

  it('is said at the end while the running call draws no row', () => {
    const todos = { todos: [{ content: 'Review', status: 'pending' }] };
    const log = [event(3, 'tool_use', { id: 't', name: 'TodoWrite', input: todos })];
    render(list([READY, STARTED, ...log], 'standard'));
    expect(onlyReadOut(status())).toBe(false);
    expect(screen.getAllByRole('timer', { hidden: true })).toHaveLength(1);
  });

  it.each(['compact', 'standard', 'detailed'] as const)(
    'is left to the row of a setup or a request being retried in %s',
    (presentation) => {
      const setup = event(1, 'lifecycle', { phase: 'workspace_preparing' });
      const { unmount } = render(list([setup], presentation, { run: 'settingUp' }));
      const words = screen.getAllByText('Setting up sandbox…');
      expect(words.filter((element) => !onlyReadOut(element))).toHaveLength(1);
      expect(onlyReadOut(status())).toBe(true);
      unmount();

      const retry = event(5, 'lifecycle', { phase: 'api_retry', attempt: 2, max_retries: 9 });
      const { rerender } = render(list([...RUNNING, TESTED, retry], presentation));
      expect(screen.getByText(/Retrying \(2 of 9\)/)).toBeVisible();
      expect(status()).toHaveTextContent(/^$/);

      // Over, the retry no longer says what the run waits for.
      rerender(list([...RUNNING, TESTED, retry, { ...SAID, id: 6, seq: 6 }], presentation));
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
