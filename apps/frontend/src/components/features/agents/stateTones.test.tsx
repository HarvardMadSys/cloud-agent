// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { contrast, NON_TEXT, THEMES, themeColor } from '@/styles/colorTestSupport';
import { RunStatusPill } from './job-detail/RunStatusPill';
import { runState } from './runState';
import { RUN_STATE_TONES, TONE_FILL } from './stateTones';
import { ConversationStatusIcon } from './sidebar/ConversationStatusIcon';
import type { AgentJob } from './types';

afterEach(cleanup);

const turn = {
  id: 'job-1',
  threadId: 'thread-1',
  turnNo: 1,
  createdAt: '2026-12-21T12:00:00Z',
  startedAt: '2026-12-21T12:00:05Z',
} satisfies Partial<AgentJob>;

/** The colour a class list gives, whether as a fill or as a glyph's colour. */
function colour(element: Element | null): string | undefined {
  return element?.getAttribute('class')?.match(/\b(?:bg|text)-(status-\w+|muted)\b/)?.[1];
}

it.each([
  ['done', 'idle', undefined, 'Done', 'Done', 'status-success'],
  ['cancelled', 'idle', undefined, 'Stopped', 'Stopped', 'status-warning'],
  ['failed', 'failed', undefined, 'Failed', 'Failed', 'status-error'],
  ['running', 'running', undefined, 'Setting up', 'Running', 'status-info'],
  ['running', 'running', 'Starting agent', 'Starting agent', 'Running', 'status-info'],
  ['running', 'running', 'Waiting for first response', 'Awaiting reply', 'Running', 'status-info'],
  ['running', 'running', 'Thinking', 'Thinking', 'Running', 'status-info'],
  ['running', 'running', 'Running tool call', 'Running tool', 'Running', 'status-info'],
  ['queued', 'queued', undefined, 'Queued', 'Queued', 'muted'],
] as const)(
  'colours a %s turn (%s, %s) alike in the header’s pill and the sidebar’s icon',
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
        <ConversationStatusIcon job={job} />
      </LocaleProvider>,
    );
    const pill = screen.getByRole('group', { name: 'Run status' });
    expect(pill).toHaveTextContent(pillLabel);
    const icon = screen.getByRole('img', { name: iconLabel });
    expect(colour(pill.firstElementChild)).toBe(expected);
    expect(colour(icon.querySelector('svg'))).toBe(expected);
    // Every step of a running turn pulses in both. The pill's dot also pulses
    // while the turn is queued, since its time counts then; the sidebar's
    // clock does not.
    const running = state === 'running';
    expect(pill.firstElementChild!.classList.contains('ui-pulse')).toBe(
      running || state === 'queued',
    );
    expect(icon.classList.contains('ui-pulse')).toBe(running);
  },
);

// A turn that ended because its agent was not signed in to its owner's plan
// waits for that sign-in: the sidebar has said so in amber, and the pill said
// Failed in red. Other causes of a failure still read as one in both.
it.each([
  ['subscription_sign_in_required', 'Waiting for sign-in', 'status-warning'],
  ['site_misconfigured', 'Failed', 'status-error'],
  ['repository_too_large', 'Failed', 'status-error'],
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
        <ConversationStatusIcon job={job} />
      </LocaleProvider>,
    );
    const pill = screen.getByRole('group', { name: 'Run status' });
    expect(pill).toHaveTextContent(`${label}·3s`);
    const icon = screen.getByRole('img', { name: label });
    expect(colour(pill.firstElementChild)).toBe(expected);
    expect(colour(icon.querySelector('svg'))).toBe(expected);
    // The run has ended: neither pulses.
    expect(pill.firstElementChild!.classList.contains('ui-pulse')).toBe(false);
    expect(icon.classList.contains('ui-pulse')).toBe(false);
  },
);

// A failure cause is its turn's own, while the conversation's state is the
// whole conversation's. Once a later turn exists, an earlier turn that failed
// for want of a sign-in waits for nothing, even when the later one failed
// too. The sidebar's row reads the conversation's latest turn, and the pill
// on either turn says what the row says.
it.each([
  ['site_misconfigured', 1, 'Failed', 'status-error'],
  ['site_misconfigured', 2, 'Failed', 'status-error'],
  ['subscription_sign_in_required', 2, 'Waiting for sign-in', 'status-warning'],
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
        <ConversationStatusIcon job={second} />
      </LocaleProvider>,
    );
    const pill = screen.getByRole('group', { name: 'Run status' });
    expect(pill).toHaveTextContent(`${label}·3s`);
    const icon = screen.getByRole('img', { name: label });
    expect(colour(pill.firstElementChild)).toBe(expected);
    expect(colour(icon.querySelector('svg'))).toBe(expected);
  },
);

// The pill's dot carries the state as a graphic, so each state's colour needs
// 3:1 on the pill's ground (`bg-surface-muted`) in both themes, at full
// strength once the run has ended (WCAG 1.4.11). The pulse of a live state
// is held to the same at its faintest in `mutedTextContrast.test.ts`.
it.each(THEMES)(
  'draws every state at 3:1 or more on the pill’s ground in the %s theme',
  (theme) => {
    const ground = themeColor(theme, 'surface-muted');
    for (const [state, tone] of Object.entries(RUN_STATE_TONES)) {
      const colour = themeColor(theme, TONE_FILL[tone].replace(/^bg-/, ''));
      expect(contrast(colour, ground), state).toBeGreaterThanOrEqual(NON_TEXT);
    }
  },
);
