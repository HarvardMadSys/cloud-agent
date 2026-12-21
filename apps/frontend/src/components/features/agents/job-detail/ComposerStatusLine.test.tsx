// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';

import type { ActivityOverview } from '../conversation/activityOverview';
import type { RunState } from '../runState';
import { useOpenThreadContext } from '../context/threadContextData';
import { ComposerStatusLine, figuresText, todoProgress } from './ComposerStatusLine';
import { useConversationMetrics } from './conversationMetrics';

vi.mock('./conversationMetrics', () => ({
  useConversationMetrics: vi.fn(),
}));
vi.mock('../context/threadContextData', () => ({
  useOpenThreadContext: vi.fn(),
}));

// The line's words as an English reader sees them.
const t: Translator = (key, vars) => translate('en', key, vars);

function overview(statuses: Array<string | undefined>): ActivityOverview {
  return {
    subagents: [],
    taskActivity: {
      kind: 'tasks',
      title: 'Tasks',
      tasks: statuses.map((status, index) => ({
        subject: `Task ${index + 1}`,
        ...(status ? { status } : {}),
        blockedBy: [],
        blocks: [],
      })),
    },
  };
}

const TODOS = overview(['completed', 'in_progress', 'pending', 'completed']);

describe('figuresText', () => {
  it('says how long the task’s runs took and how many tool calls they made', () => {
    expect(figuresText({ elapsed: '3m 44s', toolCalls: 12 }, t)).toBe(
      'Elapsed 3m 44s · 12 tool calls',
    );
  });

  it('counts tool calls in the words a turn’s own line uses, one included', () => {
    expect(figuresText({ elapsed: '12s', toolCalls: 1 }, t)).toBe('Elapsed 12s · 1 tool call');
  });

  it('leaves out a number not known yet, never writing it as 0', () => {
    expect(figuresText({ elapsed: null, toolCalls: 4 }, t)).toBe('4 tool calls');
    expect(figuresText({ elapsed: '8s', toolCalls: null }, t)).toBe('Elapsed 8s');
    expect(figuresText({ elapsed: '8s', toolCalls: 0 }, t)).toBe('Elapsed 8s');
    expect(figuresText({ elapsed: null, toolCalls: null }, t)).toBeNull();
  });
});

describe('todoProgress', () => {
  it('counts the done to-dos of all of them, those with no status included', () => {
    expect(todoProgress(TODOS)).toEqual({ done: 2, total: 4 });
    expect(todoProgress(overview([undefined, undefined]))).toEqual({ done: 0, total: 2 });
    expect(todoProgress({ subagents: [] })).toBeNull();
  });
});

describe('ComposerStatusLine', () => {
  const toggle = vi.fn();
  const line = (props: Partial<Parameters<typeof ComposerStatusLine>[0]> = {}) => (
    <ComposerStatusLine
      todo={{ overview: TODOS, open: false, toggle }}
      run="done"
      attached
      {...props}
    />
  );

  beforeEach(() => {
    vi.mocked(useConversationMetrics).mockReturnValue({
      elapsed: '3m 44s',
      leftOut: false,
      toolCalls: 12,
    });
    vi.mocked(useOpenThreadContext).mockReturnValue(undefined);
  });

  afterEach(() => {
    cleanup();
    vi.resetAllMocks();
  });

  it('says the to-dos, the time and the tool calls in one 28px line on top of the box', () => {
    const { container } = render(line());

    const row = container.firstElementChild!;
    expect(row).toHaveTextContent('To-dos2 of 4·Elapsed 3m 44s · 12 tool calls');
    expect(row).toHaveClass('h-7', 'rounded-t-lg', 'border-b-0');
    expect(row).not.toHaveClass('flex-wrap');
    const totals = screen.getByRole('group', { name: 'Task totals' });
    const figures = screen.getByText('Elapsed 3m 44s · 12 tool calls');
    expect(totals).toContainElement(figures);
    expect(figures).toHaveClass('truncate', 'whitespace-nowrap', 'min-w-0');
    expect(figures).toHaveAttribute('title', expect.stringMatching(/Context has the tokens/));
  });

  it('says on hover that the elapsed time leaves runs out, only while it does', () => {
    const metrics = { elapsed: '3m', leftOut: true, toolCalls: 31 };
    vi.mocked(useConversationMetrics).mockReturnValue(metrics);
    const { rerender } = render(line());
    const figures = () => screen.getByText('Elapsed 3m · 31 tool calls');
    expect(figures()).toHaveAttribute('title', expect.stringMatching(/leaves out runs/));

    vi.mocked(useConversationMetrics).mockReturnValue({ ...metrics, leftOut: false });
    rerender(line());
    expect(figures()).not.toHaveAttribute('title', expect.stringMatching(/leaves out runs/));
  });

  it('opens and closes the to-dos and subagents pane from the to-dos', () => {
    const { rerender } = render(line());

    const todos = screen.getByRole('button', { name: 'To-dos 2 of 4 done' });
    // The name starts with the words shown, so a reader can say them to it.
    const shown = [...todos.querySelectorAll('span')].map((part) => part.textContent).join(' ');
    expect(shown).toBe('To-dos 2 of 4');
    expect(todos.getAttribute('aria-label')!.startsWith(shown)).toBe(true);
    expect(todos).toHaveAttribute('aria-expanded', 'false');
    expect(todos).toHaveAttribute('aria-controls', 'job-activity-window');
    fireEvent.click(todos);
    expect(toggle).toHaveBeenCalledOnce();
    rerender(line({ todo: { overview: TODOS, open: true, toggle } }));
    expect(todos).toHaveAttribute('aria-expanded', 'true');
  });

  it('keeps the to-dos alone on a phone, and is not drawn there without them', () => {
    // jsdom applies no media queries; e2e/main-column.spec.ts checks the
    // layout itself.
    const { container, rerender } = render(line());
    expect(screen.getByRole('group', { name: 'Task totals' })).toHaveClass('max-sm:hidden');
    expect(container.firstElementChild).not.toHaveClass('max-sm:hidden');

    rerender(line({ todo: { overview: { subagents: [] }, open: false, toggle } }));
    expect(screen.queryByRole('button', { name: /^To-dos/ })).not.toBeInTheDocument();
    expect(container.firstElementChild).toHaveClass('max-sm:hidden');
  });

  it('pulses a dot before the time while the run is live, except under reduced motion', () => {
    const { container, rerender } = render(line({ run: 'runningTool' }));
    const dot = container.querySelector('.animate-pulse');
    expect(dot).toHaveClass('motion-reduce:animate-none');
    expect(screen.getByRole('group', { name: 'Task totals' })).toContainElement(dot as HTMLElement);

    // Queued, the steps before the agent's first output, finishing and
    // stopping are all the run going on.
    const live: RunState[] = [
      'queued',
      'settingUp',
      'starting',
      'awaitingFirst',
      'thinking',
      'finishing',
      'stopping',
    ];
    for (const run of live) {
      rerender(line({ run }));
      expect(container.querySelector('.animate-pulse'), run).not.toBeNull();
    }
    const ended: RunState[] = ['done', 'stopped', 'failed'];
    for (const run of ended) {
      rerender(line({ run }));
      expect(container.querySelector('.animate-pulse'), run).toBeNull();
    }
  });

  it('opens the Context tab from the figures, which has the rest of the numbers', () => {
    const open = vi.fn();
    vi.mocked(useOpenThreadContext).mockReturnValue(open);
    render(line());

    fireEvent.click(screen.getByRole('button', { name: 'Elapsed 3m 44s · 12 tool calls' }));
    expect(open).toHaveBeenCalledOnce();
  });

  it('sits on its own where no box is below it', () => {
    const { container } = render(line({ attached: false }));
    expect(container.firstElementChild).toHaveClass('rounded-lg', 'mb-2');
    expect(container.firstElementChild).not.toHaveClass('border-b-0');
  });

  it('keeps its height until it has something to say, so the box does not move', () => {
    vi.mocked(useConversationMetrics).mockReturnValue({
      elapsed: null,
      leftOut: false,
      toolCalls: null,
    });
    const noTodos = { todo: undefined };
    const { container, rerender } = render(line(noTodos));
    const empty = container.firstElementChild;
    expect(empty).toBeEmptyDOMElement();
    expect(empty).toHaveClass('h-7');

    vi.mocked(useConversationMetrics).mockReturnValue({
      elapsed: '8s',
      leftOut: false,
      toolCalls: null,
    });
    rerender(line(noTodos));
    expect(container.firstElementChild).toHaveClass('h-7');
    expect(screen.getByRole('group', { name: 'Task totals' })).toHaveTextContent('Elapsed 8s');
  });

  it('marks the to-dos for a moment when the list grows while the pane is closed', () => {
    vi.useFakeTimers();
    try {
      const pending = (count: number, open = false) =>
        line({
          todo: { overview: overview(Array(count).fill('pending')), open, toggle },
        });
      const { rerender } = render(pending(1));
      const todos = () => screen.getByRole('button', { name: /^To-dos \d/ });
      expect(todos()).not.toHaveAttribute('data-fresh');
      rerender(pending(2));
      expect(todos()).toHaveAttribute('data-fresh', 'true');
      expect(todos()).toHaveClass('motion-safe:animate-pulse');
      act(() => vi.advanceTimersByTime(3000));
      expect(todos()).not.toHaveAttribute('data-fresh');
      // With the pane open, the reader already sees the new to-do.
      rerender(pending(3, true));
      expect(todos()).not.toHaveAttribute('data-fresh');
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not mark the to-dos the page finds while it reads the conversation', () => {
    vi.useFakeTimers();
    try {
      const pending = (count: number, loading: boolean) =>
        line({
          todo: { overview: overview(Array(count).fill('pending')), open: false, toggle, loading },
        });
      const todos = () => screen.getByRole('button', { name: /^To-dos \d/ });
      // The history arrives in pages, and its last page with the end of the read.
      const { rerender } = render(pending(0, true));
      rerender(pending(4, true));
      expect(todos()).not.toHaveAttribute('data-fresh');
      rerender(pending(6, false));
      expect(todos()).not.toHaveAttribute('data-fresh');
      // A to-do the agent adds once the page has read the conversation is news.
      rerender(pending(7, false));
      expect(todos()).toHaveAttribute('data-fresh', 'true');
      act(() => vi.advanceTimersByTime(3000));
      expect(todos()).not.toHaveAttribute('data-fresh');
    } finally {
      vi.useRealTimers();
    }
  });

  it('lets the mark expire when the pane opens and closes while it shows', () => {
    vi.useFakeTimers();
    try {
      const pending = (count: number, open: boolean) =>
        line({
          todo: { overview: overview(Array(count).fill('pending')), open, toggle },
        });
      const todos = () => screen.getByRole('button', { name: /^To-dos \d/ });
      const { rerender } = render(pending(1, false));
      rerender(pending(2, false));
      expect(todos()).toHaveAttribute('data-fresh', 'true');
      rerender(pending(2, true));
      act(() => vi.advanceTimersByTime(1000));
      rerender(pending(2, false));
      act(() => vi.advanceTimersByTime(3000));
      expect(todos()).not.toHaveAttribute('data-fresh');
    } finally {
      vi.useRealTimers();
    }
  });

  it('is absent outside a conversation page with no to-dos', () => {
    vi.mocked(useConversationMetrics).mockReturnValue(null);
    const { container } = render(line({ todo: undefined }));
    expect(container).toBeEmptyDOMElement();
  });
});

describe('ComposerStatusLine in Chinese', () => {
  // Chinese loads on demand, and these tests read it synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  it('says the same figures in Chinese, numbers unchanged', () => {
    const zh: Translator = (key, vars) => translate('zh-CN', key, vars);

    expect(figuresText({ elapsed: '3m 44s', toolCalls: 12 }, zh)).toBe(
      '耗时 3m 44s · 12 次工具调用',
    );
    expect(zh('composer.todosLabel', { done: 2, total: 4 })).toBe('待办 2/4 已完成');
    expect(zh('threadStats.title')).toMatch(/上下文/);
  });
});
