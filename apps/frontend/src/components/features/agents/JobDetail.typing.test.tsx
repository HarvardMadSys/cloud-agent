// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { terminalListing } from '@/test/terminals';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Profiler, startTransition, useMemo } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentConfig } from '@/lib/api/agents';
import { getThreadQueue } from '@/lib/api/pendingMessages';

import { JobDetail } from './JobDetail';
import type { AgentEvent, AgentJob } from './types';

// Typing a follow-up while the turn streams. In production, React refuses an
// update once more than 50 commits in a row each leave an update behind
// (error #185, "Maximum update depth exceeded"). A keystroke that scheduled a
// second render left one behind every time, so the 51st keystroke in a row
// was refused, and its character vanished from the box.

const draftNotices = vi.hoisted(() => ({ withheld: false }));

// The draft as the page holds it, except that a test can withhold the change
// notices of one keystroke: React then never draws that keystroke, as when it
// refused the update in production.
vi.mock('./composer/useComposerDraft', async (importOriginal) => {
  const original = await importOriginal<typeof import('./composer/useComposerDraft')>();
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

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/job-live',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentConfig: vi.fn(),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
  listAgentTerminals: vi.fn().mockResolvedValue(terminalListing()),
}));

vi.mock('@/lib/api/mcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/mcp')>()),
  listMcpInvocations: vi.fn().mockResolvedValue({ invocations: [] }),
  getMcpThreadBindings: vi.fn().mockResolvedValue({ bindings: [] }),
  listMcpConnections: vi.fn().mockResolvedValue({ connections: [] }),
}));

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn().mockResolvedValue({ questions: [], attempt_id: 1 }),
  answerThreadQuestion: vi.fn(),
}));

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue({ skills: [] }) }));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn(),
  submitThreadMessage: vi.fn(),
  sendPendingMessageNow: vi.fn(),
}));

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
  return {
    id: JOB_ID,
    threadId: 'thread-live',
    title: 'Current task',
    prompt: 'Sleep for a while',
    state: 'running',
    conversationState: 'running',
    repo: 'owner/repository',
    baseRef: 'dev',
    baseSha: 'abcdef1',
    branch: 'agent/task',
    runtime: 'claude-code',
    model: 'qwen-test',
    modelConnectionId: TEST_CONNECTION,
    sandbox: 'container',
    attempts: [{ no: 1, status: 'live' }],
    currentAttemptNo: 1,
    turnNo: 1,
    historyTurns: [],
    events: Array.from({ length: streamed }, (_, index) => command(index)),
    diffFiles: [],
    diffFileDetails: [],
    diffStat: { add: 0, del: 0 },
    gates: [],
  };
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
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['qwen-test']),
      github_connected: true,
      github_install_url: null,
    }),
  );
  vi.mocked(getThreadQueue).mockImplementation(async (threadId) => ({
    thread_id: threadId,
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: JOB_ID,
    latest_turn_no: 1,
    latest_job_state: 'running',
    mid_turn_input_supported: true,
  }));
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
    await screen.findByLabelText('Model for this turn');
    const box = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Add a follow-up' });

    const drawsPerKeystroke: number[] = [];
    [...TEXT].forEach((character, index) => {
      // A streamed frame lands between two keystrokes, as the page commits them.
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
    await screen.findByLabelText('Model for this turn');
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
    // The keystrokes after it drew the composer again, with the whole text.
    expect(screen.getByRole('button', { name: 'Queue' })).toBeEnabled();
    view.rerender(<JobDetail job={running(2)} userId={OWNER} />);
    expect(box).toHaveValue(TEXT);
  });
});
