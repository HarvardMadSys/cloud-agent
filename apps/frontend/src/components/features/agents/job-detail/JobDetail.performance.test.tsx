// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { stepToggle, trajectoryLink } from '@/test/chatSteps';
import { displayJob } from '@/test/displayJob';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentJobFiles, getAgentJobGit } from '@/lib/api/agents';

import { transcriptPresentationDefaultKey } from '@/components/features/agents/conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';
import type { AgentThreadEventApi } from '@/lib/api/agents';
import type {
  AgentDiffFile,
  AgentEvent,
  AgentHistoryTurn,
  AgentJob,
} from '@/components/features/agents/types';
import { workspaceDirectory, workspaceEntry, workspaceFile } from '@/test/workspace';
import { DeferredSubagentConversation } from '@/components/features/agents/conversation/DeferredSubagentConversation';

beforeAll(() => DeferredSubagentConversation.load());

// What an interaction draws again, counted where the page's costly parts render.
const drawn = vi.hoisted(() => ({
  currentTurn: 0,
  workspace: 0,
  links: 0,
  storedSubagentLookups: 0,
  storedEvents: new Set<unknown>(),
  steps: new Set<unknown>(),
}));

vi.mock('@/components/features/agents/conversation/ChatMessages', async (importOriginal) => {
  const original =
    await importOriginal<typeof import('@/components/features/agents/conversation/ChatMessages')>();
  return {
    ...original,
    // The page draws the current turn's list; stored turns draw their own.
    EventList: (props: Parameters<typeof original.EventList>[0]) => {
      drawn.currentTurn += 1;
      return original.EventList(props);
    },
  };
});

vi.mock('@/components/features/agents/conversation/steps/stepReading', async (importOriginal) => {
  const original =
    await importOriginal<
      typeof import('@/components/features/agents/conversation/steps/stepReading')
    >();
  return {
    ...original,
    // Each step row reads its calls whenever it is drawn.
    readStep: (...args: Parameters<typeof original.readStep>) => {
      for (const event of args[0]) drawn.steps.add(event);
      return original.readStep(...args);
    },
  };
});

vi.mock('@/components/features/agents/workspace/WorkspaceTabBar', async (importOriginal) => {
  const original =
    await importOriginal<typeof import('@/components/features/agents/workspace/WorkspaceTabBar')>();
  return {
    ...original,
    WorkspaceTabBar: (props: Parameters<typeof original.WorkspaceTabBar>[0]) => {
      drawn.workspace += 1;
      return original.WorkspaceTabBar(props);
    },
  };
});

vi.mock('@/lib/workspaceLink', async (importOriginal) => {
  const original = await importOriginal<typeof import('@/lib/workspaceLink')>();
  return {
    ...original,
    workspaceLinkPath: (href: string) => {
      drawn.links += 1;
      return original.workspaceLinkPath(href);
    },
  };
});

vi.mock('@/components/features/agents/conversation/activityOverview', async (importOriginal) => {
  const original =
    await importOriginal<
      typeof import('@/components/features/agents/conversation/activityOverview')
    >();
  return {
    ...original,
    subagentStartedBy: (...args: Parameters<typeof original.subagentStartedBy>) => {
      if (drawn.storedEvents.has(args[1])) drawn.storedSubagentLookups += 1;
      return original.subagentStartedBy(...args);
    },
  };
});

const JOB_ID = 'job-live';
const THREAD_ID = 'thread-live';
const OWNER = 'owner';

function command(prefix: string, sourceEventId: number): AgentEvent {
  return {
    kind: 'tool_use',
    tool: 'Bash',
    detail: `npm test -- ${prefix}`,
    input: { command: `npm test -- ${prefix}` },
    sourceEventId,
    attemptNo: 1,
    resultState: 'received',
    output: ['ok'],
  };
}

function turnEvents(prefix: string, base: number): AgentEvent[] {
  return [
    {
      kind: 'tool_use',
      tool: 'spawn_agent',
      id: `${prefix}-agent`,
      input: { task_name: `Review ${prefix}` },
      detail: `Review ${prefix}`,
      sourceEventId: base,
      attemptNo: 1,
      resultState: 'received',
      output: [`{"agent_id":"${prefix}-worker"}`],
    },
    command(prefix, base + 1),
    {
      kind: 'message',
      text: `Done with ${prefix}: see [app.ts](file:///workspace/src/app.ts).`,
      sourceEventId: base + 2,
      attemptNo: 1,
    },
  ];
}

// As the display adapter hands them over: stored turns, unchanged rows and the
// parsed patch keep their identity from one streamed event to the next.
const STORED: AgentHistoryTurn[] = Array.from({ length: 4 }, (_, index) => ({
  jobId: `past-${index}`,
  turnNo: index + 1,
  forkable: false,
  state: 'done',
  messages: [],
  events: turnEvents(`past-${index}`, index * 10),
}));
const CURRENT = turnEvents('current', 100);
const LOCKFILE: AgentDiffFile = {
  path: 'package-lock.json',
  add: 4001,
  del: 0,
  lines: Array.from({ length: 4001 }, (_, index) => ({
    marker: 'add',
    text: `+    "dependency-${index}": "^1.${index}.0",`,
  })),
};
const SOURCE: AgentDiffFile = {
  path: 'src/app.ts',
  add: 1,
  del: 0,
  lines: [{ marker: 'add', text: '+export const ready = true;' }],
};
const DIFF_FILES = [LOCKFILE.path, SOURCE.path];
const DIFF_DETAILS = [LOCKFILE, SOURCE];

function conversation(streamed: AgentEvent[] = []): AgentJob {
  return displayJob({
    id: JOB_ID,
    threadId: THREAD_ID,
    prompt: 'Keep going',
    state: 'running',
    turnNo: STORED.length + 1,
    historyTurns: STORED,
    events: [...CURRENT, ...streamed],
    diffFiles: DIFF_FILES,
    diffFileDetails: DIFF_DETAILS,
  });
}

function followedUp(): AgentJob {
  const finished: AgentHistoryTurn = {
    jobId: JOB_ID,
    turnNo: STORED.length + 1,
    forkable: false,
    state: 'done',
    messages: [],
    events: CURRENT,
  };
  return {
    ...conversation(),
    id: 'job-next',
    prompt: 'And then',
    turnNo: STORED.length + 2,
    historyTurns: [...STORED, finished],
    events: [],
  };
}

function resetCounts() {
  drawn.currentTurn = 0;
  drawn.workspace = 0;
  drawn.links = 0;
  drawn.storedSubagentLookups = 0;
  drawn.steps.clear();
}

function storedCall(id: number): AgentThreadEventApi {
  return {
    id,
    job_id: JOB_ID,
    turn_no: STORED.length + 1,
    attempt_id: 1,
    seq: id,
    event_type: 'tool_use',
    payload: { id: `call-${id}`, name: 'Bash', input: { command: `npm test -- ${id}` } },
    created_at: null,
  };
}

async function retainWorkspace() {
  fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
  const git = await screen.findByLabelText('Git workspace');
  await waitFor(() => expect(git).toHaveTextContent('Workspace not ready'));
  fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
  expect(git).not.toBeVisible();
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  drawn.storedEvents = new Set(STORED.flatMap((turn) => turn.events));
  answerQueue(JOB_ID, 'running', {
    latest_turn_no: STORED.length + 1,
    mid_turn_input_supported: true,
  });
  vi.mocked(getAgentJobGit).mockResolvedValue({
    available: false,
  } as Awaited<ReturnType<typeof getAgentJobGit>>);
  vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
    if (path === '') {
      return workspaceDirectory({ entries: [workspaceEntry({ path: 'src', kind: 'directory' })] });
    }
    return workspaceFile({ path, content: 'export const ready = true;', size: 26 });
  });
});

afterEach(() => cleanup());

describe('job page rendering work', () => {
  it('draws neither the transcript, the workspace, nor any link again while the owner types', async () => {
    render(<JobDetail job={conversation()} userId={OWNER} />);
    await screen.findByLabelText('Model for this run');
    await retainWorkspace();

    resetCounts();
    const composer = screen.getByRole('textbox', { name: 'Add a follow-up' });
    for (const value of ['h', 'he', 'hel', 'hell', 'hello']) {
      fireEvent.change(composer, { target: { value } });
    }

    expect(composer).toHaveValue('hello');
    expect(screen.getByRole('button', { name: 'Queue' })).toBeEnabled();
    expect(drawn).toMatchObject({
      currentTurn: 0,
      workspace: 0,
      links: 0,
      storedSubagentLookups: 0,
    });
  });

  it('leaves the retained workspace and the settled turns undrawn while the current turn streams', async () => {
    const view = render(<JobDetail job={conversation()} userId={OWNER} />);
    await screen.findByLabelText('Model for this run');
    await retainWorkspace();

    resetCounts();
    let streamed: AgentEvent[] = [];
    for (let index = 0; index < 3; index += 1) {
      streamed = [...streamed, command(`streamed-${index}`, 200 + index)];
      view.rerender(<JobDetail job={conversation(streamed)} userId={OWNER} />);
    }

    expect(stepToggle('Run npm test -- streamed-2')).toBeInTheDocument();
    expect(drawn.currentTurn).toBeGreaterThan(0);
    expect(drawn).toMatchObject({ workspace: 0, links: 0, storedSubagentLookups: 0 });
    fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
    expect(screen.getByLabelText('Git workspace')).toBeVisible();
  });

  it("draws only a streamed call's own row, not the current turn's settled calls", async () => {
    let stored = [storedCall(101)];
    const view = render(<JobDetail job={conversation()} userId={OWNER} events={stored} />);
    await screen.findByLabelText('Model for this run');

    resetCounts();
    let streamed: AgentEvent[] = [];
    for (let index = 0; index < 3; index += 1) {
      streamed = [...streamed, command(`streamed-${index}`, 200 + index)];
      // Each streamed event also reaches the stored log the inspector reads.
      stored = [...stored, storedCall(200 + index)];
      view.rerender(<JobDetail job={conversation(streamed)} userId={OWNER} events={stored} />);
    }

    expect(stepToggle('Run npm test -- streamed-2')).toBeInTheDocument();
    expect(drawn.steps.size).toBe(3);
    expect([...drawn.steps].every((event) => streamed.includes(event as AgentEvent))).toBe(true);
    fireEvent.click(
      trajectoryLink('Run npm test -- current', screen.getByRole('region', { name: 'Run 5' })),
    );
    const inspector = await screen.findByRole('region', { name: 'Step details' });
    await within(inspector).findByRole('button', { name: 'Close details' });
    expect(inspector).toHaveTextContent('npm test -- 101');
  });

  it('still opens a subagent from a settled turn after the conversation has moved on', async () => {
    // Compact folds a settled turn's calls.
    localStorage.setItem(transcriptPresentationDefaultKey(OWNER), 'standard');
    const view = render(<JobDetail job={conversation()} userId={OWNER} />);
    view.rerender(<JobDetail job={conversation([command('streamed', 200)])} userId={OWNER} />);

    fireEvent.click(
      within(screen.getByRole('region', { name: 'Run 2' })).getByRole('button', {
        name: 'Switch to subagent: Review past-1',
      }),
    );
    expect(screen.getByRole('region', { name: 'Subagent: Review past-1' })).toBeInTheDocument();
  });

  it('opens a file named in a settled turn with the workspace as it is now', async () => {
    render(<JobDetail job={conversation()} userId={OWNER} />);
    const turn = within(screen.getByRole('region', { name: 'Run 1' }));

    fireEvent.click(turn.getByRole('button', { name: 'app.ts' }));
    const files = await screen.findByLabelText('Workspace files');
    await waitFor(() => expect(getAgentJobFiles).toHaveBeenCalledWith(JOB_ID, 'src/app.ts'));

    fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
    expect(files).not.toBeVisible();
    vi.mocked(getAgentJobFiles).mockClear();
    fireEvent.click(turn.getByRole('button', { name: 'app.ts' }));
    expect(screen.getByLabelText('Workspace files')).toBe(files);
    expect(files).toBeVisible();
    await waitFor(() => expect(getAgentJobFiles).toHaveBeenCalledWith(JOB_ID, 'src/app.ts'));
  });

  it('mounts the Git panel only once its tab is opened, then keeps it', async () => {
    sessionStorage.setItem(
      `agents.workspace.tabs.${OWNER}:${THREAD_ID}`,
      JSON.stringify({ selected: 'files', chats: [], nextNumber: 1 }),
    );
    render(<JobDetail job={conversation()} userId={OWNER} />);

    fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
    await screen.findByLabelText('Workspace files');
    expect(screen.queryByLabelText('Git workspace')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: /^Git/ }));
    const git = await screen.findByLabelText('Git workspace');
    fireEvent.click(screen.getByRole('tab', { name: 'Files' }));
    expect(screen.getByLabelText('Git workspace')).toBe(git);
    expect(git).not.toBeVisible();
  });

  it('lets the browser skip only stored turns that were laid out before', async () => {
    const view = render(<JobDetail job={conversation()} userId={OWNER} />);
    await screen.findByLabelText('Model for this run');
    const turn = (no: number) => screen.getByRole('region', { name: `Run ${no}` });
    const skippable = (no: number) => turn(no).classList.contains('[content-visibility:auto]');

    // The newest was the live turn a moment ago, so it is laid out, not skipped.
    for (const no of [1, 2, 3, 4]) {
      expect(turn(no)).toHaveClass('[contain-intrinsic-size:auto_1000px]');
    }
    expect([1, 2, 3, 4, 5].map(skippable)).toEqual([true, true, true, false, false]);

    const newest = turn(4);
    view.rerender(<JobDetail job={followedUp()} userId={OWNER} />);
    await screen.findByRole('region', { name: 'Run 6' });

    expect(turn(4)).toBe(newest);
    expect([1, 2, 3, 4, 5, 6].map(skippable)).toEqual([true, true, true, true, false, false]);
    expect(turn(5)).toHaveClass('[contain-intrinsic-size:auto_1000px]');
  });
});
