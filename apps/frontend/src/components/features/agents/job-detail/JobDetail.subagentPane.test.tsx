// @vitest-environment jsdom
import { answerQueue, did } from '@/test/jobDetailPage';
import { stepTitles, stepToggle, trajectoryLink } from '@/test/chatSteps';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { call, text } from '@/test/trajectories';
import { transcriptPresentationDefaultKey } from '@/components/features/agents/conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';
import { stubMedia } from '@/lib/mediaTestSupport';
import { DeferredSubagentConversation } from '@/components/features/agents/conversation/DeferredSubagentConversation';

beforeAll(() => DeferredSubagentConversation.load());

answerQueue('job-a', 'succeeded', { mid_turn_input_supported: true });

const [BACKEND, FRONTEND] = [2, 3];

/** A file that the subagent of the call `agent` read. */
const subagentRead = (agent: number, file: string) =>
  call('Read', { file_path: file }, `contents of ${file}`, { agent });

/**
 * A plan, two subagents and a call of the main agent's own. The backend reviewer reads four files
 * and answers; the frontend reviewer reads one.
 */
const PAGE = did(
  displayJob({
    id: 'job-a',
    threadId: 'thread-a',
    title: 'Task thread-a',
    prompt: 'Review the change',
  }),
  [
    call(
      'TodoWrite',
      { todos: [{ content: 'Review both halves', status: 'in_progress' }] },
      'Todos updated',
    ),
    call(
      'Agent',
      {
        description: 'Review the backend',
        prompt: 'Check the API handlers.',
        subagent_type: 'code-reviewer',
      },
      'Backend reviewed',
    ),
    call(
      'Agent',
      { description: 'Review the frontend', prompt: 'Check the forms.' },
      'Frontend reviewed',
    ),
    subagentRead(BACKEND, 'src/api.py'),
    subagentRead(BACKEND, 'src/models.py'),
    subagentRead(BACKEND, 'src/routes.py'),
    subagentRead(BACKEND, 'src/auth.py'),
    text('The handlers validate input.', { agent: BACKEND }),
    subagentRead(FRONTEND, 'src/form.tsx'),
    call('Bash', { command: 'pytest -q' }, '2 passed'),
    text('Both reviews are done.'),
  ],
);

let wide = true;

beforeEach(() => {
  wide = true;
  stubMedia((query) =>
    query === '(min-width: 1024px)' ? wide : query === 'not all and (min-width: 1024px)' && !wide,
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

/** Standard draws each step as its own row; Compact folds them. */
function renderPage() {
  localStorage.setItem(transcriptPresentationDefaultKey('reader'), 'standard');
  render(<JobDetail {...PAGE} userId="reader" />);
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
  it('draws a box for each subagent, with a row for each of its calls', () => {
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
    expect(stepTitles(backend)).toEqual([
      'Read api.py',
      'Read models.py',
      'Read routes.py',
      'Read auth.py',
    ]);
    expect(backend).toHaveTextContent('The handlers validate input.');
    expect(stepTitles(frontend)).toEqual(['Read form.tsx']);
  });

  it('takes the subagents’ work from the transcript while it shows', async () => {
    const page = renderPage();

    expect(page.transcript()).toHaveTextContent('Review the backend');
    expect(page.transcript()).toHaveTextContent('pytest -q');
    expect(page.transcript()).toHaveTextContent('Both reviews are done.');
    expect(page.transcript()).not.toHaveTextContent(/\d calls?/);
    expect(page.activity()).not.toBeInTheDocument();

    fireEvent.click(within(page.pane()!).getByRole('button', { name: 'Close subagents' }));
    expect(page.pane()).not.toBeInTheDocument();
    const toggle = screen.getByRole('button', { name: 'Show subagents (2)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await waitFor(() => expect(toggle).toHaveFocus());
    expect(page.transcript()).toHaveTextContent('4 calls');
    expect(page.transcript()).toHaveTextContent('1 call');
    fireEvent.click(stepToggle('Review the backend', page.transcript()));
    expect(stepToggle('Read auth.py', page.transcript())).toBeVisible();

    fireEvent.click(toggle);
    expect(boxes(page.pane()!)).toHaveLength(2);
    expect(page.transcript()).not.toHaveTextContent('4 calls');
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

    fireEvent.click(trajectoryLink('Run pytest -q', page.transcript()));
    expect(await screen.findByRole('region', { name: 'Step details' })).toBeVisible();
    expect(page.pane()).not.toBeInTheDocument();
    expect(page.transcript()).toHaveTextContent('4 calls');

    const toggle = screen.getByRole('button', { name: 'Show subagents (2)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(screen.queryByRole('region', { name: 'Step details' })).not.toBeInTheDocument();
    expect(boxes(page.pane()!)).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Hide subagents (2)' })).toBeInTheDocument();
  });

  it('comes back when the workspace opened over it closes', () => {
    const page = renderPage();
    fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
    expect(page.pane()).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
    expect(boxes(page.pane()!)).toHaveLength(2);
  });

  it('leaves the subagents to their own sheet where the page is too narrow for it', () => {
    wide = false;
    const page = renderPage();

    expect(page.pane()).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /subagents \(\d+\)$/ })).not.toBeInTheDocument();
    expect(page.transcript()).toHaveTextContent('4 calls');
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
    expect(page.transcript()).toHaveTextContent('4 calls');
    expect(screen.getByRole('button', { name: 'Show subagents (2)' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );

    const before = saved();
    fireEvent.click(screen.getByRole('button', { name: 'Show subagents (2)' }));
    expect(page.activity()).not.toBeInTheDocument();
    expect(boxes(page.pane()!)).toHaveLength(2);
    expect(page.transcript()).not.toHaveTextContent('4 calls');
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
