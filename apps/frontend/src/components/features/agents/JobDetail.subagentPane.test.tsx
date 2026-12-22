// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { storedOnClock } from '@/test/storedEvents';
import { displayEvents } from './adapt/transcriptFold';
import { transcriptPresentationDefaultKey } from './conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';

answerQueue('job-a', 'succeeded', { mid_turn_input_supported: true });

const stored = (id: number, type: string, payload: Record<string, unknown>) =>
  storedOnClock(id, type, payload, { job_id: 'job-a' });

/** A subagent's call and its result, both naming the call that started it. */
function subagentRead(id: number, parent: string, file: string): AgentThreadEventApi[] {
  return [
    stored(id, 'tool_use', {
      id: `read-${id}`,
      name: 'Read',
      input: { file_path: file },
      parent_tool_use_id: parent,
    }),
    stored(id + 1, 'tool_result', {
      tool_use_id: `read-${id}`,
      content: `contents of ${file}`,
      parent_tool_use_id: parent,
    }),
  ];
}

/**
 * A plan, two subagents and a call of the main agent's own. The backend
 * reviewer reads four files and answers; the frontend reviewer reads one.
 */
const STORED = [
  stored(1, 'tool_use', {
    id: 'plan-1',
    name: 'TodoWrite',
    input: { todos: [{ content: 'Review both halves', status: 'in_progress' }] },
  }),
  stored(2, 'tool_result', { tool_use_id: 'plan-1', content: 'Todos updated' }),
  stored(3, 'tool_use', {
    id: 'toolu_backend',
    name: 'Agent',
    input: {
      description: 'Review the backend',
      prompt: 'Check the API handlers.',
      subagent_type: 'code-reviewer',
    },
  }),
  stored(4, 'tool_use', {
    id: 'toolu_frontend',
    name: 'Agent',
    input: { description: 'Review the frontend', prompt: 'Check the forms.' },
  }),
  ...subagentRead(10, 'toolu_backend', 'src/api.py'),
  ...subagentRead(12, 'toolu_backend', 'src/models.py'),
  ...subagentRead(14, 'toolu_backend', 'src/routes.py'),
  ...subagentRead(16, 'toolu_backend', 'src/auth.py'),
  stored(18, 'message', {
    text: 'The handlers validate input.',
    parent_tool_use_id: 'toolu_backend',
  }),
  ...subagentRead(20, 'toolu_frontend', 'src/form.tsx'),
  stored(30, 'tool_result', { tool_use_id: 'toolu_backend', content: 'Backend reviewed' }),
  stored(31, 'tool_result', { tool_use_id: 'toolu_frontend', content: 'Frontend reviewed' }),
  stored(32, 'tool_use', { id: 'tests', name: 'Bash', input: { command: 'pytest -q' } }),
  stored(33, 'tool_result', { tool_use_id: 'tests', content: '2 passed' }),
  stored(34, 'message', { text: 'Both reviews are done.' }),
];

const JOB = displayJob({
  id: 'job-a',
  threadId: 'thread-a',
  title: 'Task thread-a',
  prompt: 'Review the change',
  events: displayEvents(STORED).map((event) => ({ ...event, attemptNo: 1 })),
});

let wide = true;

beforeEach(() => {
  wide = true;
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches:
        query === '(min-width: 1024px)'
          ? wide
          : query === 'not all and (min-width: 1024px)' && !wide,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

/** Standard draws each call as its own row; Compact, the default, folds them. */
function renderPage() {
  localStorage.setItem(transcriptPresentationDefaultKey('reader'), 'standard');
  render(<JobDetail job={JOB} events={STORED} threadJobs={[]} userId="reader" />);
  return {
    transcript: () => screen.getByRole('region', { name: 'Task progress' }),
    pane: () => screen.queryByRole('region', { name: 'Subagents' }),
    activity: () => screen.queryByRole('region', { name: 'To-dos pane' }),
    showActivity: (list: 'to-dos' | 'subagents' = 'to-dos') =>
      fireEvent.click(screen.getByRole('button', { name: `Show ${list}` })),
  };
}

function boxes(pane: HTMLElement) {
  const list = within(pane).getByRole('list', { name: 'Subagents of this run' });
  return within(list)
    .getAllByRole('article')
    .filter((box) => box.parentElement?.parentElement === list);
}

describe('the subagent pane', () => {
  it('draws a box for each subagent, with its calls folded to the latest two', () => {
    const page = renderPage();

    const pane = page.pane()!;
    expect(pane).toHaveAttribute('id', 'job-subagent-pane');
    const toggle = screen.getByRole('button', { name: 'Hide subagents (2)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(toggle).toHaveAttribute('aria-controls', 'job-subagent-pane');
    expect(toggle).toHaveTextContent('2');

    const [backend, frontend, ...rest] = boxes(pane);
    expect(rest).toEqual([]);
    expect(backend).toHaveAccessibleName('Review the backend');
    expect(frontend).toHaveAccessibleName('Review the frontend');
    expect(backend).toHaveTextContent('code-reviewer');
    expect(within(backend).getByText('Instructions from the main agent')).toBeInTheDocument();
    expect(within(backend).getByRole('button', { name: '+2 more' })).toBeInTheDocument();
    expect(backend).toHaveTextContent('src/routes.py');
    expect(backend).toHaveTextContent('src/auth.py');
    expect(backend).not.toHaveTextContent('src/api.py');
    expect(backend).toHaveTextContent('The handlers validate input.');
    expect(backend).not.toHaveTextContent('src/form.tsx');
    expect(frontend).toHaveTextContent('src/form.tsx');
    expect(within(frontend).queryByRole('button', { name: /more$/ })).not.toBeInTheDocument();

    fireEvent.click(within(backend).getByRole('button', { name: '+2 more' }));
    expect(backend).toHaveTextContent('src/api.py');
    expect(backend).toHaveTextContent('src/models.py');
  });

  it('takes the subagents’ work from the transcript while it shows', async () => {
    const page = renderPage();

    expect(page.transcript()).toHaveTextContent('Review the backend');
    expect(page.transcript()).toHaveTextContent('pytest -q');
    expect(page.transcript()).toHaveTextContent('Both reviews are done.');
    expect(page.transcript()).not.toHaveTextContent('src/auth.py');
    expect(page.transcript()).not.toHaveTextContent('src/form.tsx');
    expect(page.activity()).not.toBeInTheDocument();

    fireEvent.click(within(page.pane()!).getByRole('button', { name: 'Close subagents' }));
    expect(page.pane()).not.toBeInTheDocument();
    const toggle = screen.getByRole('button', { name: 'Show subagents (2)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await waitFor(() => expect(toggle).toHaveFocus());
    expect(page.transcript()).toHaveTextContent('src/auth.py');
    expect(page.transcript()).toHaveTextContent('src/form.tsx');

    fireEvent.click(toggle);
    expect(boxes(page.pane()!)).toHaveLength(2);
    expect(page.transcript()).not.toHaveTextContent('src/auth.py');
  });

  it('switches Chat to a subagent from its box and marks the box current', () => {
    const page = renderPage();

    const [backend] = boxes(page.pane()!);
    fireEvent.click(
      within(backend).getByRole('button', { name: 'Switch to subagent: Review the backend' }),
    );

    const conversation = screen.getByRole('region', { name: 'Subagent: Review the backend' });
    expect(conversation).toHaveTextContent('The handlers validate input.');
    expect(backend).toHaveAttribute('aria-current', 'true');
    expect(backend).toHaveTextContent('Current');
    expect(within(backend).queryByRole('button', { name: /^Switch to subagent/ })).toBeNull();
    const [, frontend] = boxes(page.pane()!);
    expect(frontend).not.toHaveAttribute('aria-current');
  });

  it('gives the right-hand region to the inspector and takes it back from its toggle', async () => {
    const page = renderPage();

    fireEvent.click(
      within(page.transcript()).getByRole('button', { name: 'Inspect Bash: pytest -q' }),
    );
    expect(await screen.findByRole('region', { name: 'Step details' })).toBeVisible();
    expect(page.pane()).not.toBeInTheDocument();
    expect(page.transcript()).toHaveTextContent('src/auth.py');

    const toggle = screen.getByRole('button', { name: 'Show subagents (2)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(screen.queryByRole('region', { name: 'Step details' })).not.toBeInTheDocument();
    expect(boxes(page.pane()!)).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Hide subagents (2)' })).toBeInTheDocument();
  });

  it('leaves the subagents to their own sheet where the page is too narrow for it', () => {
    wide = false;
    const page = renderPage();

    expect(page.pane()).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /subagents \(\d+\)$/ })).not.toBeInTheDocument();
    expect(page.transcript()).toHaveTextContent('src/auth.py');
    page.showActivity('subagents');
    const sheet = screen.getByRole('dialog', { name: 'Subagents pane' });
    expect(within(sheet).getByRole('region', { name: 'Subagents details' })).toBeVisible();
    fireEvent.click(within(sheet).getByRole('button', { name: 'Close subagents' }));
    page.showActivity();
    expect(screen.getByRole('dialog', { name: 'To-dos pane' })).toBeVisible();
    expect(screen.queryByRole('dialog', { name: 'Subagents pane' })).not.toBeInTheDocument();
  });
});

function saved(): Record<string, string | null> {
  const entries: Record<string, string | null> = {};
  for (let index = 0; index < localStorage.length; index += 1) {
    const key = localStorage.key(index)!;
    entries[key] = localStorage.getItem(key);
  }
  return entries;
}

describe('the to-dos and subagents pane', () => {
  it('takes the right-hand region from the subagent pane and gives it back', () => {
    const page = renderPage();
    expect(page.pane()).toBeInTheDocument();

    page.showActivity();
    expect(page.pane()).not.toBeInTheDocument();
    const activity = page.activity()!;
    expect(within(activity).getByRole('region', { name: 'To-dos details' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Show subagents' })).not.toBeInTheDocument();
    expect(activity).not.toHaveTextContent('Review the backend');
    expect(page.transcript()).toHaveTextContent('src/auth.py');
    expect(screen.getByRole('button', { name: 'Show subagents (2)' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );

    const before = saved();
    fireEvent.click(screen.getByRole('button', { name: 'Show subagents (2)' }));
    expect(page.activity()).not.toBeInTheDocument();
    expect(boxes(page.pane()!)).toHaveLength(2);
    expect(page.transcript()).not.toHaveTextContent('src/auth.py');
    expect(saved()).toEqual(before);
  });

  it('starts closed on every task, and closing it hands focus to its toggle', async () => {
    let page = renderPage();
    expect(page.activity()).not.toBeInTheDocument();

    page.showActivity();
    expect(page.activity()).toBeVisible();
    cleanup();
    page = renderPage();
    expect(page.activity()).not.toBeInTheDocument();

    page.showActivity();
    fireEvent.click(within(page.activity()!).getByRole('button', { name: 'Close to-dos' }));
    expect(page.activity()).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Show to-dos' })).toHaveFocus());
    expect(saved()).not.toHaveProperty('agents.activity.open');
  });

  it('closes when the reader leaves Chat', () => {
    const page = renderPage();
    page.showActivity();
    expect(page.activity()).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    expect(page.activity()).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'chat' }));
    expect(page.activity()).not.toBeInTheDocument();

    for (const view of ['trajectory', 'context']) {
      fireEvent.click(screen.getByRole('button', { name: view }));
      expect(
        screen.queryByRole('button', { name: /^(Show|Hide) (to-dos|subagents)$/ }),
      ).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /^To-dos \d/ })).not.toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole('button', { name: 'chat' }));
    expect(screen.getByRole('button', { name: 'Show to-dos' })).toBeVisible();
    expect(screen.getByRole('button', { name: /^To-dos \d/ })).toBeVisible();
  });

  it('resizes from its seam between 300 and 640px, and keeps the width', () => {
    // Wide enough that the pane's own maximum is the bound, not half the window.
    vi.stubGlobal('innerWidth', 1600);
    let page = renderPage();
    page.showActivity();
    const pane = () => page.activity()!.style.getPropertyValue('--job-activity-width');
    const seam = () => screen.getByRole('separator', { name: 'Resize to-dos' });
    expect(seam()).toHaveAttribute('aria-valuenow', '360');
    expect(seam()).toHaveAttribute('aria-valuemin', '300');
    expect(seam()).toHaveAttribute('aria-valuemax', '640');

    fireEvent.keyDown(seam(), { key: 'ArrowLeft' });
    expect(seam()).toHaveAttribute('aria-valuenow', '376');
    expect(pane()).toBe('376px');
    fireEvent.keyDown(seam(), { key: 'ArrowRight', shiftKey: true });
    expect(seam()).toHaveAttribute('aria-valuenow', '312');
    fireEvent.keyDown(seam(), { key: 'ArrowRight' });
    fireEvent.keyDown(seam(), { key: 'ArrowRight' });
    expect(seam()).toHaveAttribute('aria-valuenow', '300');
    fireEvent.keyDown(seam(), { key: 'Home' });
    fireEvent.keyDown(seam(), { key: 'ArrowLeft' });
    expect(seam()).toHaveAttribute('aria-valuenow', '640');
    fireEvent.keyDown(seam(), { key: 'ArrowRight', shiftKey: true });
    expect(localStorage.getItem('agents.activity.width')).toBe('576');

    cleanup();
    page = renderPage();
    expect(page.activity()).not.toBeInTheDocument();
    page.showActivity();
    expect(pane()).toBe('576px');
    expect(seam()).toHaveAttribute('aria-valuenow', '576');
  });

  it('opens as a sheet on a narrow page', async () => {
    wide = false;
    const page = renderPage();
    expect(screen.queryByRole('dialog', { name: 'To-dos pane' })).not.toBeInTheDocument();

    page.showActivity();
    const sheet = screen.getByRole('dialog', { name: 'To-dos pane' });
    expect(sheet).toHaveAttribute('aria-modal', 'true');
    await waitFor(() => expect(sheet).toHaveFocus());
    fireEvent.keyDown(sheet, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'To-dos pane' })).not.toBeInTheDocument();
  });
});
