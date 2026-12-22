// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobEventApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { displayEvents } from '../adapt/transcriptFold';
import { EventList } from './ChatMessages';
import type { TranscriptPresentation } from './transcriptPresentation';
import { hiddenRows, showsLiveStatus } from './transcriptStatus';

const jobId = 'ajob_1';
/** Seconds into the run, as a recorded time. */
const at = (seconds: number) => `2026-12-19T10:00:${String(seconds).padStart(2, '0')}Z`;

function event(
  id: number,
  event_type: string,
  payload: Record<string, unknown> = {},
  seconds?: number,
): AgentJobEventApi {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: seconds === undefined ? null : at(seconds),
  };
}

/** A first turn's setup in a temporary workspace, as the host and control plane record it. */
const SETUP = [
  event(1, 'lifecycle', { phase: 'started' }, 0),
  event(2, 'lifecycle', { phase: 'workspace_preparing' }, 1),
  event(3, 'lifecycle', { phase: 'checked_out', temporary: true }, 9),
  event(4, 'lifecycle', { phase: 'workspace_ready' }, 15),
  event(5, 'lifecycle', { phase: 'init' }, 16),
];

/** Claude Code's `api_retry` notices, numbered from `first`, the last at `seconds`. */
function retries(first: number, count: number, seconds: number, extra = {}): AgentJobEventApi[] {
  return Array.from({ length: count }, (_, index) =>
    event(
      first + index,
      'lifecycle',
      {
        phase: 'api_retry',
        attempt: index + 1,
        max_retries: 15,
        retry_delay_ms: 18000,
        error_status: 529,
        ...extra,
      },
      seconds - (count - 1 - index),
    ),
  );
}

function list(
  log: AgentJobEventApi[],
  options: {
    live?: boolean;
    presentation?: TranscriptPresentation;
    completed?: boolean;
    firstRun?: boolean;
    startedAt?: string;
  } = {},
) {
  const events = displayEvents(log, RUNNING_JOB);
  return <EventList events={events} jobId={jobId} {...options} />;
}

const anchor = (id: number) => document.querySelector(`[data-block-key="${jobId}:e${id}"]`);

/** The space a row's padding classes leave above and below it, in Tailwind steps. */
function padding(row: Element): { top: number; bottom: number } {
  let top = 0;
  let bottom = 0;
  for (const element of [row, ...row.querySelectorAll('*')]) {
    for (const name of element.classList) {
      const [, side, size] = /^p([ytb])-(\d+)$/.exec(name) ?? [];
      if (side === undefined) continue;
      if (side !== 'b') top += Number(size);
      if (side !== 't') bottom += Number(size);
    }
  }
  return { top, bottom };
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("a sandbox's setup", () => {
  it('is one row that counts the seconds since the run was claimed, then settles as ready', () => {
    // Claimed four seconds before the container ran, which is the first milestone.
    const startedAt = '2026-12-19T09:59:56Z';
    vi.setSystemTime(at(4));
    const { rerender } = render(list(SETUP.slice(0, 2), { live: true, startedAt }));

    const row = anchor(1) as HTMLElement;
    expect(row).toHaveTextContent(/^Setting up sandbox…8s$/);
    expect(screen.getByRole('timer')).toHaveTextContent('8s');
    act(() => vi.advanceTimersByTime(2000));
    expect(row).toHaveTextContent(/^Setting up sandbox…10s$/);
    expect(screen.queryByText(/Run started|Preparing workspace/i)).not.toBeInTheDocument();

    rerender(list(SETUP.slice(0, 3), { live: true, startedAt }));
    expect(anchor(1)).toBe(row);
    expect(row).toHaveTextContent(/^Setting up sandbox…/);

    rerender(list(SETUP, { live: true, startedAt }));
    // The same row, now ready, with how long it took on the same clock.
    expect(anchor(1)).toBe(row);
    expect(row).toHaveTextContent(/^Sandbox ready19s$/);
    expect(
      screen.getByTitle('Container started in 4s, workspace prepared in 15s'),
    ).toHaveTextContent('Sandbox ready');
    expect(screen.queryByRole('timer')).not.toBeInTheDocument();
    expect(screen.queryByText(/workspace|Agent ready/i)).not.toBeInTheDocument();
    // Every milestone keeps its reading anchor, laid over the one row.
    for (const id of [2, 3, 4, 5]) expect(row).toContainElement(anchor(id) as HTMLElement);
  });

  it('names the workspace’s part where nothing says when the run was claimed', () => {
    vi.setSystemTime(at(8));
    const { rerender } = render(list(SETUP.slice(0, 2), { live: true }));
    expect(anchor(1)).toHaveTextContent(/^Setting up sandbox…8s$/);
    rerender(list(SETUP));
    expect(anchor(1)).toHaveTextContent(/^Sandbox readyworkspace prepared in 15s$/);
    // The row's start is its newest run's, which these milestones came before.
    rerender(list(SETUP, { startedAt: at(40) }));
    expect(anchor(1)).toHaveTextContent(/^Sandbox readyworkspace prepared in 15s$/);
  });

  it('reads as ready in a stored turn, and as one milestone each in the Detailed view', () => {
    const { rerender } = render(list(SETUP, { startedAt: at(0) }));
    expect(anchor(1)).toHaveTextContent(/^Sandbox ready15s$/);

    rerender(list(SETUP, { presentation: 'detailed' }));
    expect(
      [1, 2, 3, 4, 5].map((id) => (anchor(id) as HTMLElement).textContent?.toLowerCase()),
    ).toEqual([
      'run started',
      'preparing workspace',
      'empty workspace ready',
      'workspace ready',
      'agent ready',
    ]);
    expect(screen.queryByText('Sandbox ready')).not.toBeInTheDocument();
  });

  it('is told step by step when it never got ready', () => {
    vi.setSystemTime(at(30));
    render(
      list(
        [
          ...SETUP.slice(0, 2),
          event(3, 'error', { text: 'setup failed (1): missing package example' }, 29),
        ],
        { live: true },
      ),
    );

    expect(anchor(1)).toHaveTextContent(/^run started$/i);
    expect(anchor(2)).toHaveTextContent(/^preparing workspace$/i);
    expect(anchor(3)).toHaveTextContent('setup failed (1): missing package example');
    expect(screen.queryByText(/Sandbox ready|Setting up sandbox/)).not.toBeInTheDocument();
  });

  it("says what a first run's milestones mean under the one row", () => {
    render(list(SETUP, { firstRun: true }));

    const row = anchor(1) as HTMLElement;
    expect(within(row).getByText('Sandbox ready')).toBeVisible();
    expect(row).toHaveTextContent(/keeps going if you close this page/);
    expect(row).toHaveTextContent(/Creating an isolated sandbox for this task/);
    expect(row).toHaveTextContent(/starts from an empty folder/);
  });

  it('leaves the agent announcing itself later in a turn as it was', () => {
    render(
      list([
        ...SETUP,
        event(6, 'message', { text: 'Looking.' }),
        event(7, 'lifecycle', { phase: 'init' }),
      ]),
    );

    expect(anchor(7)).toHaveTextContent(/^agent ready$/i);
  });

  it('has the space above and below of the rows around it', () => {
    render(list([...SETUP, ...retries(6, 1, 20)]));

    expect(padding(anchor(1) as HTMLElement)).toEqual({ top: 2, bottom: 2 });
    expect(padding(anchor(1) as HTMLElement)).toEqual(padding(anchor(6) as HTMLElement));
  });
});

describe('the agent ending its turn', () => {
  const ENDED = [
    ...SETUP,
    event(6, 'message', { text: 'Done.' }),
    event(7, 'lifecycle', { phase: 'result' }),
  ];

  it('never says Agent finished outside the Detailed view, running or ended', () => {
    for (const presentation of ['compact', 'standard'] as const) {
      const { rerender, unmount } = render(list(ENDED, { live: true, presentation }));
      expect(screen.queryByText('Agent finished')).not.toBeInTheDocument();
      expect(anchor(7)).toBeNull();
      rerender(list(ENDED, { presentation, completed: true }));
      expect(screen.getByText('Done.')).toBeInTheDocument();
      expect(screen.queryByText('Agent finished')).not.toBeInTheDocument();
      expect(anchor(7)).toBeNull();
      unmount();
    }
  });

  it('is listed in the Detailed view as soon as it is recorded, as every record is', () => {
    render(list(ENDED, { live: true, presentation: 'detailed' }));
    expect(screen.getByText('Agent finished')).toBeInTheDocument();
    expect(anchor(7)).not.toBeNull();
    const events = displayEvents(ENDED, RUNNING_JOB);
    expect(hiddenRows(events, 'detailed')).toEqual([]);
  });

  it('leaves the line that says the run is finishing as the transcript’s end', () => {
    const events = displayEvents(ENDED, RUNNING_JOB);
    expect(showsLiveStatus(true, events, 'standard')).toBe(true);
    expect(hiddenRows(events, 'standard')).toEqual([events.length - 1]);
  });
});

describe('the line that says what the run does', () => {
  it('leaves a sandbox being set up to its own row, outside the Detailed view', () => {
    const settingUp = displayEvents(SETUP.slice(0, 3), RUNNING_JOB);
    expect(showsLiveStatus(true, settingUp, 'standard')).toBe(false);
    expect(showsLiveStatus(true, settingUp, 'detailed')).toBe(true);
    expect(showsLiveStatus(true, displayEvents(SETUP, RUNNING_JOB), 'standard')).toBe(true);
    // Nothing recorded yet: no row says it, so the line does.
    expect(showsLiveStatus(true, [], 'standard')).toBe(true);
    expect(showsLiveStatus(false, [], 'standard')).toBe(false);
  });
});

describe('a model provider being retried', () => {
  const opening = [...SETUP, ...retries(6, 6, 20)];

  it('is one row with the latest try, its limit and a countdown to the next', () => {
    vi.setSystemTime(at(20));
    render(list(opening, { live: true }));

    const row = anchor(6) as HTMLElement;
    expect(row).toHaveTextContent(
      'The model provider is busy. Retrying (6 of 15), next try in 18s.',
    );
    act(() => vi.advanceTimersByTime(5000));
    expect(row).toHaveTextContent('next try in 13s.');
    act(() => vi.advanceTimersByTime(14000));
    expect(row).toHaveTextContent(/^The model provider is busy\. Retrying \(6 of 15\)…$/);
    // One row: the later notices took its place rather than adding their own.
    expect(screen.getAllByText(/model provider/)).toHaveLength(1);
    for (const id of [7, 8, 9, 10, 11]) expect(anchor(id)).toBeNull();
  });

  it('counts down from the latest notice when the notices have no recorded time', () => {
    const untimed = (count: number) =>
      retries(1, count, count).map((notice) => ({ ...notice, created_at: null }));
    vi.setSystemTime(at(0));
    const { rerender } = render(list(untimed(1), { live: true }));
    const row = anchor(1) as HTMLElement;
    expect(row).toHaveTextContent('Retrying (1 of 15), next try in 18s.');
    act(() => vi.advanceTimersByTime(15000));
    expect(row).toHaveTextContent('next try in 3s.');

    // The second notice folds into the row: its wait starts when it arrives.
    rerender(list(untimed(2), { live: true }));
    expect(anchor(1)).toBe(row);
    expect(row).toHaveTextContent('Retrying (2 of 15), next try in 18s.');
    act(() => vi.advanceTimersByTime(5000));
    expect(row).toHaveTextContent('next try in 13s.');
  });

  it('becomes a quiet note in the past tense once the answer arrives', () => {
    vi.setSystemTime(at(40));
    const { rerender } = render(list(opening, { live: true }));
    const row = anchor(6) as HTMLElement;

    rerender(list([...opening, event(12, 'message', { text: 'Here it is.' }, 39)], { live: true }));

    expect(anchor(6)).toBe(row);
    expect(row).toHaveTextContent(/^The model provider was busy\. Retried 6 times\.$/);
    expect(row.querySelector('.animate-spin')).toBeNull();
  });

  it('is in the past tense in a turn that is not running', () => {
    render(list(retries(1, 1, 5)));

    expect(anchor(1)).toHaveTextContent('The model provider was busy. Retried 1 time.');
  });

  it('says a 503 is the provider being unavailable', () => {
    vi.setSystemTime(at(5));
    render(list(retries(1, 2, 5, { error_status: 503 }), { live: true }));

    expect(anchor(1)).toHaveTextContent(
      'The model provider is temporarily unavailable. Retrying (2 of 15), next try in 18s.',
    );
  });

  it.each([
    [{ retry_delay_ms: 0, attempt: 1 }, 'The model provider is busy. Retrying (1)…'],
    [{ retry_delay_ms: 4500 }, 'The model provider is busy. Retrying, next try in 5s.'],
    [
      { retry_delay_ms: -1, attempt: '2', max_retries: Number.NaN },
      'The model provider is busy. Retrying…',
    ],
  ])('does not invent missing timing or counts: %j', (payload, text) => {
    vi.setSystemTime(at(1));
    render(list([event(1, 'lifecycle', { phase: 'api_retry', ...payload }, 1)], { live: true }));

    expect((anchor(1) as HTMLElement).textContent).toBe(text);
  });
});

describe('diagnostics and recovered tool errors', () => {
  /** A turn that recovered from a failed call, with what the host adds about it. */
  const RECOVERED = [
    event(1, 'tool_use', { id: 'a', name: 'Bash', input: { command: 'npm test' } }),
    event(2, 'tool_result', { tool_use_id: 'a', content: 'exit 1', is_error: true }),
    event(3, 'tool_use', { id: 'b', name: 'Bash', input: { command: 'npm ci && npm test' } }),
    event(4, 'tool_result', { tool_use_id: 'b', content: 'ok' }),
    event(5, 'message', { text: 'Tests pass now.' }),
    event(6, 'error', { detail: '1 tool call(s) failed', first: 'exit 1' }),
    event(7, 'lifecycle', { phase: 'shared_tool_errors_observed', count: 1 }),
    event(8, 'error', {
      subtype: 'error_during_execution',
      text: '[ede_diagnostic] result_type=user last_content_type=n/a stop_reason=tool_use',
    }),
  ];
  const DIAGNOSTICS = /tool call\(s\) failed|Some tools encountered errors|ede_diagnostic/;

  it.each(['compact', 'standard'] as const)(
    'are left out of the %s view, and the failed call still says it failed',
    (presentation) => {
      render(list(RECOVERED, { presentation }));

      expect(document.body).not.toHaveTextContent(DIAGNOSTICS);
      for (const id of [6, 7, 8]) expect(anchor(id)).toBeNull();
      expect(screen.getByText('Call failed')).toBeVisible();
      expect(screen.getByText('Tests pass now.')).toBeVisible();
    },
  );

  it('are listed in the Detailed view as they were recorded', () => {
    render(list(RECOVERED, { presentation: 'detailed' }));

    expect(anchor(6)).toHaveTextContent('1 tool call(s) failed');
    expect(anchor(7)).toHaveTextContent('Some tools encountered errors');
    expect(anchor(8)).toHaveTextContent(
      '[ede_diagnostic] result_type=user last_content_type=n/a stop_reason=tool_use',
    );
  });

  it("are listed in the Detailed view under the owner's error they came with", () => {
    const events = displayEvents(
      [event(1, 'error', { text: 'Reached maximum number of turns (8); [ede_diagnostic] x=y' })],
      RUNNING_JOB,
    );
    const view = (presentation: TranscriptPresentation) => (
      <EventList events={events} jobId={jobId} presentation={presentation} />
    );
    const { rerender } = render(view('standard'));
    expect(anchor(1)).toHaveTextContent(/^Reached maximum number of turns \(8\)$/);

    rerender(view('detailed'));
    const row = anchor(1) as HTMLElement;
    expect(within(row).getByText('Reached maximum number of turns (8)')).toBeVisible();
    expect(within(row).getByText('[ede_diagnostic] x=y')).toBeVisible();
  });

  it('do not keep a status that is still current from being the last row', () => {
    vi.setSystemTime(at(3));
    render(
      list([...retries(1, 1, 3), event(2, 'lifecycle', { phase: 'shared_tool_errors_observed' })], {
        live: true,
        presentation: 'standard',
      }),
    );

    expect(anchor(1)).toHaveTextContent('The model provider is busy. Retrying (1 of 15)');
  });
});

describe('a cancelled call', () => {
  it('says Cancelled on a plain chip, not that it failed', () => {
    render(
      list([
        event(1, 'tool_use', { id: 'a', name: 'Bash', input: { command: 'sleep 600' } }),
        event(2, 'tool_result', {
          tool_use_id: 'a',
          content: '[Request interrupted by user for tool use]',
          is_error: true,
          native_tool_status: 'cancelled',
        }),
      ]),
    );

    const chip = within(screen.getByRole('list', { name: 'Tool calls' })).getByRole('listitem');
    expect(chip).toHaveTextContent('Cancelled');
    expect(chip).not.toHaveTextContent('Call failed');
    expect(chip.className).not.toMatch(/rose|amber/);
    const mark = chip.querySelector('[data-outcome]') as HTMLElement;
    expect(mark).toHaveAttribute('data-outcome', 'cancelled');
    expect(mark.className).toContain('text-muted');
  });
});
