// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { contrast, NON_TEXT, THEMES, themeColor } from '@/design/tests/colorTestSupport';
import { RunStatusPill } from './job-detail/RunStatusPill';
import { runState } from './runState';
import { TONE_FILL, TONE_GROUND } from '@/design/colors/states';
import { RUN_STATE_TONES } from './stateTones';
import { RowMark } from '@/test/rowMark';
import type { AgentJob } from './types';

afterEach(cleanup);

const turn = {
  id: 'job-1',
  threadId: 'thread-1',
  turnNo: 1,
  createdAt: '2026-12-21T12:00:00Z',
  startedAt: '2026-12-21T12:00:05Z',
} satisfies Partial<AgentJob>;

function colour(element: Element | null): string | undefined {
  return element
    ?.getAttribute('class')
    ?.match(/\b(?:bg|text)-(status-[a-z-]+|muted)(?![\w-])/)?.[1];
}

it.each([
  ['done', 'idle', undefined, 'Done', null, 'status-success-mark'],
  ['cancelled', 'idle', undefined, 'Stopped', null, 'muted'],
  ['failed', 'failed', undefined, 'Failed', 'Failed', 'status-error-mark'],
  ['running', 'running', undefined, 'Setting up', 'Running', 'status-info'],
  ['running', 'running', 'Thinking', 'Thinking', 'Running', 'status-info'],
  ['queued', 'queued', undefined, 'Queued', 'Queued', 'muted'],
] as const)(
  'colours a %s turn (%s, %s) in the header’s pill, and in the sidebar’s mark alike',
  (state, conversationState, liveNote, pillLabel, iconLabel, expected) => {
    const job = {
      ...turn,
      state,
      conversationState,
      liveNote,
      finishedAt: state === 'running' || state === 'queued' ? null : '2026-12-21T12:01:00Z',
    } as AgentJob;
    render(
      <LocaleProvider>
        <RunStatusPill job={job} run={runState(job, { latest: true })} />
        <RowMark job={job} />
      </LocaleProvider>,
    );
    const pill = screen.getByRole('group', { name: 'Run status' });
    expect(pill).toHaveTextContent(pillLabel);
    expect(colour(pill.firstElementChild)).toBe(expected);
    const working = state === 'running' || state === 'queued';
    expect(pill.firstElementChild!.classList.contains('ui-pulse')).toBe(working);
    if (!iconLabel) {
      expect(screen.queryByRole('img')).not.toBeInTheDocument();
      return;
    }
    const icon = screen.getByRole('img', { name: iconLabel });
    expect(colour(icon.querySelector('[class*="text-"]'))).toBe(
      state === 'running' ? 'status-info-mark' : expected,
    );
  },
);

it('names and colours a running turn that waits for a sign-in alike in both', () => {
  const job = {
    ...turn,
    state: 'running',
    conversationState: 'running',
    signInWait: true,
  } as AgentJob;
  render(
    <LocaleProvider>
      <RunStatusPill job={job} run={runState(job, { latest: true })} />
      <RowMark job={job} />
    </LocaleProvider>,
  );
  const pill = screen.getByRole('group', { name: 'Run status' });
  expect(pill).toHaveTextContent('Waiting for sign-in');
  expect(colour(pill.firstElementChild)).toBe('status-warning-line');
  const icon = screen.getByRole('img', { name: 'Waiting for sign-in' });
  expect(colour(icon.querySelector('svg'))).toBe('status-warning-line');
});

it.each([
  ['subscription_sign_in_required', 'Waiting for sign-in', 'status-warning-line'],
  ['site_misconfigured', 'Failed', 'status-error-mark'],
  ['repository_too_large', 'Failed', 'status-error-mark'],
] as const)(
  'names and colours a turn that failed with %s alike in the header’s pill and the sidebar’s icon',
  (failureCause, label, expected) => {
    const job = {
      ...turn,
      state: 'failed',
      conversationState: 'failed',
      failureCause,
      finishedAt: '2026-12-21T12:00:08Z',
    } as AgentJob;
    render(
      <LocaleProvider>
        <RunStatusPill job={job} run={runState(job, { latest: true })} />
        <RowMark job={job} />
      </LocaleProvider>,
    );
    const pill = screen.getByRole('group', { name: 'Run status' });
    expect(pill).toHaveTextContent(`${label} 3s`);
    const icon = screen.getByRole('img', { name: label });
    expect(colour(pill.firstElementChild)).toBe(expected);
    expect(colour(icon.querySelector('svg'))).toBe(expected);
    expect(pill.firstElementChild!.classList.contains('ui-pulse')).toBe(false);
  },
);

// Once a later turn exists, an earlier turn that failed for want of a sign-in waits for nothing.
it.each([
  ['site_misconfigured', 1, 'Failed', 'status-error-mark'],
  ['site_misconfigured', 2, 'Failed', 'status-error-mark'],
  ['subscription_sign_in_required', 2, 'Waiting for sign-in', 'status-warning-line'],
] as const)(
  'after a first turn failed for want of a sign-in and a second with %s, shows turn %d as the row does',
  (secondCause, shown, label, expected) => {
    const failed = { state: 'failed', conversationState: 'failed' } as const;
    const first = {
      ...turn,
      ...failed,
      failureCause: 'subscription_sign_in_required',
      finishedAt: '2026-12-21T12:00:08Z',
    } as AgentJob;
    const second = {
      ...turn,
      ...failed,
      id: 'job-2',
      turnNo: 2,
      failureCause: secondCause,
      finishedAt: '2026-12-21T12:00:08Z',
    } as AgentJob;
    const job = shown === 1 ? first : second;
    render(
      <LocaleProvider>
        <RunStatusPill job={job} run={runState(job, { latest: job === second })} />
        <RowMark job={second} />
      </LocaleProvider>,
    );
    const pill = screen.getByRole('group', { name: 'Run status' });
    expect(pill).toHaveTextContent(`${label} 3s`);
    const icon = screen.getByRole('img', { name: label });
    expect(colour(pill.firstElementChild)).toBe(expected);
    expect(colour(icon.querySelector('svg'))).toBe(expected);
  },
);

// The pill's dot carries the state as a graphic, so each state's colour needs
// 3:1 on the pill's ground (`TONE_GROUND`) in both themes, at full
// strength once the run has ended (WCAG 1.4.11). The pulse of a live state
// is held to the same at its faintest in `mutedTextContrast.test.ts`.
it.each(THEMES)(
  'draws every state at 3:1 or more on the pill’s ground in the %s theme',
  (theme) => {
    for (const [state, tone] of Object.entries(RUN_STATE_TONES)) {
      const ground = themeColor(theme, TONE_GROUND[tone].replace(/^bg-/, ''));
      const colour = themeColor(theme, TONE_FILL[tone].replace(/^bg-/, ''));
      expect(contrast(colour, ground), state).toBeGreaterThanOrEqual(NON_TEXT);
    }
  },
);
