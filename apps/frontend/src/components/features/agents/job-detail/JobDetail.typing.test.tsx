// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Profiler, startTransition, useMemo } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { JobDetail } from './JobDetail';
import type { AgentEvent, AgentJob } from '@/components/features/agents/types';

// React refuses an update once more than 50 commits in a row each leave an update behind (error
// #185): a keystroke that scheduled a second render had the 51st refused and its character lost.

const draftNotices = vi.hoisted(() => ({ withheld: false }));

// A test can withhold one keystroke's change notices: React then never draws it, as when it refused
// the update.
vi.mock('@/components/features/agents/composer/useComposerDraft', async (importOriginal) => {
  const original =
    await importOriginal<typeof import('@/components/features/agents/composer/useComposerDraft')>();
  return {
    ...original,
    useComposerDraftStore: (options: Parameters<typeof original.useComposerDraftStore>[0]) => {
      const store = original.useComposerDraftStore(options);
      return useMemo(
        () => ({
          ...store,
          subscribe: (onChange: () => void) =>
            store.subscribe(() => {
              if (!draftNotices.withheld) onChange();
            }),
        }),
        [store],
      );
    },
  };
});

const JOB_ID = 'job-live';
const OWNER = 'owner';
const TEXT = 'keep sleeping and do not stop';

function command(index: number): AgentEvent {
  return {
    kind: 'tool_use',
    tool: 'Bash',
    detail: `sleep 1 && echo ${index}`,
    input: { command: `sleep 1 && echo ${index}` },
    sourceEventId: 100 + index,
    attemptNo: 1,
    resultState: 'received',
    output: [String(index)],
  };
}

function running(streamed: number): AgentJob {
  return displayJob({
    id: JOB_ID,
    threadId: 'thread-live',
    prompt: 'Sleep for a while',
    state: 'running',
    historyTurns: [],
    events: Array.from({ length: streamed }, (_, index) => command(index)),
    diffFileDetails: [],
  });
}

/** One typed character, as the browser reports it: the box's new text, then `input`. */
function type(box: HTMLTextAreaElement, character: string) {
  const start = box.selectionStart;
  const text = `${box.value.slice(0, start)}${character}${box.value.slice(box.selectionEnd)}`;
  fireEvent.change(box, { target: { value: text } });
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  draftNotices.withheld = false;
  answerQueue(JOB_ID, 'running', { mid_turn_input_supported: true });
});

afterEach(() => cleanup());

describe('typing a follow-up while the turn streams', () => {
  it('draws each keystroke once, so a fast typist never builds an update loop', async () => {
    let commits = 0;
    const page = (streamed: number) => (
      <Profiler id="job" onRender={() => (commits += 1)}>
        <JobDetail job={running(streamed)} userId={OWNER} />
      </Profiler>
    );
    const view = render(page(0));
    await screen.findByLabelText('Model for this run');
    const box = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Add a follow-up' });

    const drawsPerKeystroke: number[] = [];
    [...TEXT].forEach((character, index) => {
      act(() => startTransition(() => view.rerender(page(index + 1))));
      const before = commits;
      type(box, character);
      drawsPerKeystroke.push(commits - before);
    });

    expect(box).toHaveValue(TEXT);
    expect(drawsPerKeystroke).toEqual([...TEXT].map(() => 1));
  });

  it('keeps a keystroke in the box when React does not draw it', async () => {
    const view = render(<JobDetail job={running(0)} userId={OWNER} />);
    await screen.findByLabelText('Model for this run');
    const box = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Add a follow-up' });
    view.rerender(<JobDetail job={running(1)} userId={OWNER} />);

    // The "e" of "sleeping" is never drawn, as React refused it in production,
    // and the next keystroke arrives before anything else is drawn.
    const withheld = TEXT.indexOf('e', 6);
    [...TEXT].forEach((character, index) => {
      draftNotices.withheld = index === withheld;
      type(box, character);
      draftNotices.withheld = false;
    });

    expect(box).toHaveValue(TEXT);
    expect(screen.getByRole('button', { name: 'Queue' })).toBeEnabled();
    view.rerender(<JobDetail job={running(2)} userId={OWNER} />);
    expect(box).toHaveValue(TEXT);
  });
});
