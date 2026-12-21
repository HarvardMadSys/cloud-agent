// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';

import { ThreadStatsBar, statsText } from './ThreadStatsBar';
import { useOpenThreadContext } from '../context/threadContextData';
import { useConversationMetrics } from '../job-detail/conversationMetrics';

vi.mock('../job-detail/conversationMetrics', () => ({
  useConversationMetrics: vi.fn(),
}));
vi.mock('../context/threadContextData', () => ({
  useOpenThreadContext: vi.fn(),
}));

// The bar's words as an English reader sees them.
const t: Translator = (key, vars) => translate('en', key, vars);

describe('statsText', () => {
  it('says it is the task’s, how long its turns ran and how many tool calls they made', () => {
    expect(statsText({ elapsed: '3m 44s', toolCalls: 12 }, t)).toBe('Task 3m 44s · 12 tool calls');
  });

  it('counts tool calls in the words a turn’s own line uses, one included', () => {
    expect(statsText({ elapsed: '12s', toolCalls: 1 }, t)).toBe('Task 12s · 1 tool call');
    expect(t('turnFooter.toolCalls.one', { count: 1 })).toBe('1 tool call');
  });

  it('leaves out a number not known yet, never writing it as 0', () => {
    expect(statsText({ elapsed: null, toolCalls: 4 }, t)).toBe('Task 4 tool calls');
    expect(statsText({ elapsed: '8s', toolCalls: null }, t)).toBe('Task 8s');
    expect(statsText({ elapsed: '8s', toolCalls: 0 }, t)).toBe('Task 8s');
    expect(statsText({ elapsed: null, toolCalls: null }, t)).toBeNull();
  });
});

describe('ThreadStatsBar', () => {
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

  it('shows the conversation in one line that does not wrap beside the workspace', () => {
    render(<ThreadStatsBar />);

    const region = screen.getByLabelText('Task totals');
    const line = screen.getByText('Task 3m 44s · 12 tool calls');
    expect(region).toContainElement(line);
    // One element, cut short rather than wrapped when the column narrows.
    expect(region.children).toHaveLength(1);
    expect(region).not.toHaveClass('flex-wrap');
    expect(line).toHaveClass('truncate', 'whitespace-nowrap', 'min-w-0');
    expect(line).toHaveAttribute('title', expect.stringMatching(/Context has the tokens/));
  });

  it('says on hover that the elapsed time leaves runs out, only while it does', () => {
    const metrics = { elapsed: '3m', leftOut: true, toolCalls: 31 };
    vi.mocked(useConversationMetrics).mockReturnValue(metrics);
    const { rerender } = render(<ThreadStatsBar />);
    const line = () => screen.getByText('Task 3m · 31 tool calls');
    expect(line()).toHaveAttribute('title', expect.stringMatching(/leaves out runs/));

    vi.mocked(useConversationMetrics).mockReturnValue({ ...metrics, leftOut: false });
    rerender(<ThreadStatsBar />);
    expect(line()).not.toHaveAttribute('title', expect.stringMatching(/leaves out runs/));
  });

  it('is not drawn on a phone, where the sticky composer already takes the height', () => {
    // jsdom applies no media queries; e2e/phone-layout.spec.ts checks the
    // layout itself at 320 x 568 and 1280 x 720.
    render(<ThreadStatsBar />);

    const region = screen.getByLabelText('Task totals');
    expect(region).toHaveClass('max-sm:hidden', 'flex');
  });

  it('opens the Context tab, which has the rest of the numbers', () => {
    const open = vi.fn();
    vi.mocked(useOpenThreadContext).mockReturnValue(open);
    render(<ThreadStatsBar />);

    fireEvent.click(screen.getByRole('button', { name: 'Task 3m 44s · 12 tool calls' }));

    expect(open).toHaveBeenCalledOnce();
  });

  it('is plain text where no Context tab can be opened', () => {
    render(<ThreadStatsBar />);

    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByText('Task 3m 44s · 12 tool calls')).toBeInTheDocument();
  });

  it('keeps its line’s height while it has nothing to say, so the composer does not move', () => {
    // It used to be absent until the first figure arrived, and the composer
    // above it moved up by a line when it did.
    vi.mocked(useConversationMetrics).mockReturnValue({
      elapsed: null,
      leftOut: false,
      toolCalls: null,
    });
    const { container, rerender } = render(<ThreadStatsBar />);
    const empty = container.firstElementChild;
    expect(empty).toBeEmptyDOMElement();
    expect(empty).toHaveClass('h-[18px]', 'mt-1.5');
    expect(screen.queryByLabelText('Task totals')).not.toBeInTheDocument();

    vi.mocked(useConversationMetrics).mockReturnValue({
      elapsed: '8s',
      leftOut: false,
      toolCalls: null,
    });
    rerender(<ThreadStatsBar />);
    expect(container.firstElementChild).toBe(empty);
    expect(empty).toHaveClass('h-[18px]', 'mt-1.5');
    expect(screen.getByLabelText('Task totals')).toHaveTextContent('Task 8s');
  });

  it('is absent outside a conversation page', () => {
    vi.mocked(useConversationMetrics).mockReturnValue(null);
    const { container } = render(<ThreadStatsBar />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe('ThreadStatsBar in Chinese', () => {
  // Chinese loads on demand, and these tests read it synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  it('says the same two numbers in Chinese, numbers unchanged', () => {
    const zh: Translator = (key, vars) => translate('zh-CN', key, vars);

    expect(statsText({ elapsed: '3m 44s', toolCalls: 12 }, zh)).toBe('任务 3m 44s · 12 次工具调用');
    expect(zh('threadStats.title')).toMatch(/上下文/);
    expect(zh('turnFooter.thisRun')).toBe('本次运行');
  });
});
