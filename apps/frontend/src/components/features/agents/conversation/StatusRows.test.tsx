// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { stepToggle, workLine } from '@/test/chatSteps';
import { attemptLog, call, happened, text, told } from '@/test/trajectories';
import { turnRows } from '../adapt/turnRows';
import { EventList } from './ChatMessages';
import type { TranscriptPresentation } from './transcriptPresentation';

const jobId = 'ajob_1';
/** Seconds into the run, as a recorded time. */
const at = (seconds: number) => `2026-12-19T10:00:${String(seconds).padStart(2, '0')}Z`;

type Told = ReturnType<typeof told>;

const phase = (name: string, seconds: number, fields: Partial<Told> = {}) =>
  happened(name, {}, { started_at: at(seconds), ...fields });
const failure = (output: string) => told('event', { name: 'error', output, state: 'failed' });

const PREPARING = phase('workspace_preparing', 1, { state: 'open' });

/** A first turn's setup in a temporary workspace, as the host and control plane record it. */
const SETUP = [
  phase('started', 0),
  { ...PREPARING, state: 'done', duration_ms: 14000 } as const,
  phase('checked_out', 9, { data: { temporary: true } }),
  phase('init', 16),
];

/** Claude Code's `api_retry` notices, the last at `seconds`. */
function retries(count: number, seconds: number, extra = {}, output?: string): Told[] {
  return Array.from({ length: count }, (_, index) => {
    const data = {
      attempt: index + 1,
      max_retries: 15,
      retry_delay_ms: 18000,
      error_status: 529,
      ...extra,
    };
    return happened('api_retry', data, { output, started_at: at(seconds - (count - 1 - index)) });
  });
}

interface Options {
  live?: boolean;
  presentation?: TranscriptPresentation;
  completed?: boolean;
  firstRun?: boolean;
}

/** `spans` as Chat draws them, of an attempt claimed at `claimedAt`. */
function list(spans: Told[], options: Options = {}, claimedAt: string | null = null) {
  const status = options.live ? 'running' : 'finished';
  const events = turnRows([attemptLog(spans, { started_at: claimedAt, status })]);
  return <EventList events={events} jobId={jobId} {...options} />;
}

const anchor = (id: number) => document.querySelector(`[data-block-key="${jobId}:e1:${id}"]`);

/** The space a row's padding classes leave above and below it, in Tailwind steps. */
function padding(row: Element): { top: number; bottom: number } {
  let top = 0;
  let bottom = 0;
  for (const element of [row, ...row.querySelectorAll('*')]) {
    for (const name of element.classList) {
      const [, side, size] = /^p([ytb])-([\d.]+)$/.exec(name) ?? [];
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
  localStorage.clear();
  vi.useRealTimers();
});

describe('what went wrong in the sandbox', () => {
  const incidents = [
    happened('sandbox_incident', { incident: 'checkpoint_too_large' }),
    happened('sandbox_incident', {
      incident: 'mcp_server_failed',
      alias: 'my_docs',
      server_phase: 'crashed',
    }),
  ];

  it('says what the owner can do', () => {
    render(list(incidents));
    expect(anchor(1)).toHaveTextContent('Push or download the work you need.');
    expect(anchor(2)).toHaveTextContent('my_docs stopped unexpectedly.');
  });

  it('is said in the reader’s language', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(<LocaleProvider>{list(incidents)}</LocaleProvider>);
    expect(anchor(1)).toHaveTextContent('请推送或下载你需要的内容。');
    expect(anchor(2)).toHaveTextContent('my_docs 意外停止，下次使用时会重新启动。');
  });
});

describe("a sandbox's setup", () => {
  it('is one row that counts the seconds since the run was claimed, then settles as ready', () => {
    // Claimed four seconds before the container ran, which is the first milestone.
    const claimedAt = '2026-12-19T09:59:56Z';
    vi.setSystemTime(at(4));
    const { rerender } = render(list([SETUP[0], PREPARING], { live: true }, claimedAt));

    const row = anchor(1) as HTMLElement;
    expect(row).toHaveTextContent(/^Setting up sandbox…8s$/);
    expect(screen.getByRole('timer')).toHaveTextContent('8s');
    act(() => vi.advanceTimersByTime(2000));
    expect(row).toHaveTextContent(/^Setting up sandbox…10s$/);
    expect(screen.queryByText(/Run started|Preparing workspace/i)).not.toBeInTheDocument();

    rerender(list([SETUP[0], PREPARING, SETUP[2]], { live: true }, claimedAt));
    expect(anchor(1)).toBe(row);
    expect(row).toHaveTextContent(/^Setting up sandbox…/);

    rerender(list(SETUP, { live: true }, claimedAt));
    // The same row, now ready, with how long it took on the same clock.
    expect(anchor(1)).toBe(row);
    expect(row).toHaveTextContent(/^Sandbox ready19s$/);
    expect(
      screen.getByTitle('Container started in 4s, workspace prepared in 15s'),
    ).toHaveTextContent('Sandbox ready');
    expect(screen.queryByRole('timer')).not.toBeInTheDocument();
    expect(screen.queryByText(/workspace|Agent ready/i)).not.toBeInTheDocument();
    // Every milestone keeps its reading anchor, laid over the one row.
    for (const id of [2, 3, 4]) expect(row).toContainElement(anchor(id) as HTMLElement);
  });

  it('names the workspace’s part where nothing says when the run was claimed', () => {
    vi.setSystemTime(at(8));
    const { rerender } = render(list([SETUP[0], PREPARING], { live: true }));
    expect(anchor(1)).toHaveTextContent(/^Setting up sandbox…8s$/);
    rerender(list(SETUP));
    expect(anchor(1)).toHaveTextContent(/^Sandbox readyworkspace prepared in 15s$/);
  });

  it('reads as ready in a stored turn, at both levels that draw it', () => {
    const { rerender } = render(list(SETUP, {}, at(0)));
    expect(anchor(1)).toHaveTextContent(/^Sandbox ready15s$/);

    rerender(list(SETUP, { presentation: 'detailed' }, at(0)));
    expect(anchor(1)).toHaveTextContent(/^Sandbox ready15s$/);
    expect(screen.queryByText(/workspace ready|agent ready/i)).not.toBeInTheDocument();
  });

  it('is told step by step when it never got ready', () => {
    vi.setSystemTime(at(30));
    const failed = failure('setup failed (1): missing package example');
    render(list([SETUP[0], PREPARING, failed], { live: true }));

    expect(anchor(1)).toHaveTextContent(/^run started$/i);
    expect(anchor(2)).toHaveTextContent(/^preparing workspace$/i);
    expect(anchor(3)).toHaveTextContent('setup failed (1): missing package example');
    expect(screen.queryByText(/Sandbox ready|Setting up sandbox/)).not.toBeInTheDocument();
  });

  it('keeps the output of a failed script as written', () => {
    const failed = failure('Environment setup failed (1): npm ci\nno node_modules, superseded');
    render(list([SETUP[0], PREPARING, failed], { live: true }));

    expect(anchor(3)?.textContent).toBe(
      'The environment’s setup script failed with exit code 1.\nnpm ci\nno node_modules, superseded',
    );
  });

  it("says what a first run's milestones mean under the one row", () => {
    render(list(SETUP, { firstRun: true }));

    const row = anchor(1) as HTMLElement;
    expect(within(row).getByText('Sandbox ready')).toBeVisible();
    expect(row).toHaveTextContent(/keeps going if you close this page/);
    expect(row).toHaveTextContent(/Creating a sandbox for this task/);
    expect(row).toHaveTextContent(/starts from an empty folder/);
  });

  it('leaves the agent announcing itself later in a turn as it was', () => {
    render(list([...SETUP, text('Looking.'), happened('init')]));

    expect(anchor(6)).toHaveTextContent(/^agent ready$/i);
  });

  it('has the space above and below of the rows around it', () => {
    render(list([...SETUP, ...retries(1, 20)]));

    expect(padding(anchor(1) as HTMLElement)).toEqual({ top: 1.5, bottom: 1.5 });
    expect(padding(anchor(1) as HTMLElement)).toEqual(padding(anchor(5) as HTMLElement));
  });
});

describe('a model provider being retried', () => {
  const opening = [...SETUP, ...retries(6, 20)];

  it('is one row with the latest try, its limit and a countdown to the next', () => {
    vi.setSystemTime(at(20));
    render(list(opening, { live: true }));

    const row = anchor(5) as HTMLElement;
    expect(row).toHaveTextContent(
      'The model provider is busy. Retrying (6 of 15), next try in 18s.',
    );
    act(() => vi.advanceTimersByTime(5000));
    expect(row).toHaveTextContent('next try in 13s.');
    act(() => vi.advanceTimersByTime(14000));
    expect(row).toHaveTextContent(/^The model provider is busy\. Retrying \(6 of 15\)…$/);
    // One row: the later notices took its place rather than adding their own.
    expect(screen.getAllByText(/model provider/)).toHaveLength(1);
    for (const id of [6, 7, 8, 9, 10]) expect(anchor(id)).toBeNull();
  });

  it('counts down from the latest notice when the notices have no recorded time', () => {
    const untimed = (count: number) =>
      retries(count, count).map((notice) => ({ ...notice, started_at: null }));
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
    const row = anchor(5) as HTMLElement;

    rerender(list([...opening, text('Here it is.')], { live: true }));

    expect(anchor(5)).toBe(row);
    expect(row).toHaveTextContent(/^The model provider was busy\. Retried 6 times\.$/);
    expect(row.querySelector('.animate-spin')).toBeNull();
  });

  it('is in the past tense in a turn that is not running', () => {
    render(list(retries(1, 5)));

    expect(anchor(1)).toHaveTextContent('The model provider was busy. Retried 1 time.');
  });

  it('says a 503 is the provider being unavailable', () => {
    vi.setSystemTime(at(5));
    render(list(retries(2, 5, { error_status: 503 }), { live: true }));

    expect(anchor(1)).toHaveTextContent(
      'The model provider is temporarily unavailable. Retrying (2 of 15), next try in 18s.',
    );
  });

  it('gives the reason the CLI reported', () => {
    vi.setSystemTime(at(5));
    const notice = retries(2, 5, {}, 'Internal server error.');
    const { rerender } = render(list(notice, { live: true }));

    expect(anchor(1)).toHaveTextContent(
      'The request to the model provider failed: Internal server error. Retrying (2 of 15), next try in 18s.',
    );
    rerender(list(notice));
    expect(anchor(1)).toHaveTextContent(
      'The request to the model provider failed: Internal server error. Retried 2 times.',
    );
  });

  it.each([
    [{ retry_delay_ms: 0, attempt: 1 }, 'The model provider is busy. Retrying (1)…'],
    [{ retry_delay_ms: 4500 }, 'The model provider is busy. Retrying, next try in 5s.'],
    [
      { retry_delay_ms: -1, attempt: '2', max_retries: Number.NaN },
      'The model provider is busy. Retrying…',
    ],
  ])('does not invent missing timing or counts: %j', (payload, words) => {
    vi.setSystemTime(at(1));
    render(list([happened('api_retry', payload, { started_at: at(1) })], { live: true }));

    expect((anchor(1) as HTMLElement).textContent).toBe(words);
  });
});

describe('diagnostics and recovered tool errors', () => {
  /** A turn that recovered from a failed call, with what the host adds about it. */
  const RECOVERED = [
    call('Bash', { command: 'npm test' }, 'exit 1', { state: 'failed' }),
    call('Bash', { command: 'npm ci && npm test' }, 'ok'),
    text('Tests pass now.'),
    failure('1 tool call(s) failed'),
    happened('shared_tool_errors_observed', { count: 1 }),
    failure('[ede_diagnostic] result_type=user last_content_type=n/a stop_reason=tool_use'),
  ];
  const DIAGNOSTICS = /tool call\(s\) failed|Some tools encountered errors|ede_diagnostic/;

  it.each(['compact', 'standard', 'detailed'] as const)(
    'are left out of the %s view, and the failed call still says it failed',
    (presentation) => {
      render(list(RECOVERED, { presentation }));

      expect(document.body).not.toHaveTextContent(DIAGNOSTICS);
      expect(screen.getByText('Tests pass now.')).toBeVisible();
      if (presentation === 'compact') fireEvent.click(workLine('2 steps, 1 failed'));
      expect(stepToggle('Run npm test')).toHaveTextContent('Call failed');
      expect(stepToggle('Run npm ci && npm test')).not.toHaveTextContent('Call failed');
    },
  );

  it.each(['compact', 'standard', 'detailed'] as const)(
    "are left out of the owner's error they came with in the %s view",
    (presentation) => {
      const words = 'Reached maximum number of turns (8); [ede_diagnostic] x=y';
      render(list([failure(words)], { presentation }));
      expect(anchor(1)).toHaveTextContent(/^Reached maximum number of turns \(8\)$/);
    },
  );

  it('do not keep a status that is still current from being the last row', () => {
    vi.setSystemTime(at(3));
    render(list([...retries(1, 3), happened('shared_tool_errors_observed')], { live: true }));

    expect(anchor(1)).toHaveTextContent('The model provider is busy. Retrying (1 of 15)');
  });
});
