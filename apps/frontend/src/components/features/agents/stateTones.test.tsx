// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { RunStatusPill } from './job-detail/RunStatusPill';
import { runState } from './runState';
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
  // A finished turn has no mark in the sidebar: only the pill colours it.
  ['done', 'idle', undefined, 'Done', null, 'status-success'],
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
        <RunStatusPill job={job} run={runState(job)} />
        <ConversationStatusIcon job={job} />
      </LocaleProvider>,
    );
    const pill = screen.getByRole('group', { name: 'Run status' });
    expect(pill).toHaveTextContent(pillLabel);
    expect(colour(pill.firstElementChild)).toBe(expected);
    if (iconLabel === null) {
      expect(screen.queryByRole('img')).not.toBeInTheDocument();
      return;
    }
    const icon = screen.getByRole('img', { name: iconLabel });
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
