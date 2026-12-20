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
  it('says how long the turns ran and how many steps they took, and nothing else', () => {
    expect(statsText({ elapsed: '3m 44s', steps: 29 }, t)).toBe('3m 44s · 29 steps');
  });

  it('singularizes one step', () => {
    expect(statsText({ elapsed: '12s', steps: 1 }, t)).toBe('12s · 1 step');
  });

  it('keeps the trajectory’s floor mark while a turn has no elapsed time yet', () => {
    expect(statsText({ elapsed: '≥ 3m', steps: 31 }, t)).toBe('≥ 3m · 31 steps');
  });

  it('leaves out a number not known yet, never writing it as 0', () => {
    expect(statsText({ elapsed: null, steps: 4 }, t)).toBe('4 steps');
    expect(statsText({ elapsed: '8s', steps: null }, t)).toBe('8s');
    expect(statsText({ elapsed: '8s', steps: 0 }, t)).toBe('8s');
    expect(statsText({ elapsed: null, steps: null }, t)).toBeNull();
  });
});

describe('ThreadStatsBar', () => {
  beforeEach(() => {
    vi.mocked(useConversationMetrics).mockReturnValue({ elapsed: '3m 44s', steps: 29 });
    vi.mocked(useOpenThreadContext).mockReturnValue(undefined);
  });

  afterEach(() => {
    cleanup();
    vi.resetAllMocks();
  });

  it('shows the conversation in one line that does not wrap beside the workspace', () => {
    render(<ThreadStatsBar />);

    const region = screen.getByLabelText('Conversation totals');
    const line = screen.getByText('3m 44s · 29 steps');
    expect(region).toContainElement(line);
    // One element, cut short rather than wrapped when the column narrows.
    expect(region.children).toHaveLength(1);
    expect(region).not.toHaveClass('flex-wrap');
    expect(line).toHaveClass('truncate', 'whitespace-nowrap', 'min-w-0');
    expect(line).toHaveAttribute('title', expect.stringMatching(/Context has the tokens/));
  });

  it('is not drawn on a phone, where the sticky composer already takes the height', () => {
    // jsdom applies no media queries; e2e/phone-layout.spec.ts checks the
    // layout itself at 320 x 568 and 1280 x 720.
    render(<ThreadStatsBar />);

    const region = screen.getByLabelText('Conversation totals');
    expect(region).toHaveClass('max-sm:hidden', 'flex');
  });

  it('opens the Context tab, which has the rest of the numbers', () => {
    const open = vi.fn();
    vi.mocked(useOpenThreadContext).mockReturnValue(open);
    render(<ThreadStatsBar />);

    fireEvent.click(screen.getByRole('button', { name: '3m 44s · 29 steps' }));

    expect(open).toHaveBeenCalledOnce();
  });

  it('is plain text where no Context tab can be opened', () => {
    render(<ThreadStatsBar />);

    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByText('3m 44s · 29 steps')).toBeInTheDocument();
  });

  it('stays absent until there is something to say, rather than showing an empty line', () => {
    vi.mocked(useConversationMetrics).mockReturnValue({ elapsed: null, steps: null });
    const { container, rerender } = render(<ThreadStatsBar />);
    expect(container).toBeEmptyDOMElement();

    vi.mocked(useConversationMetrics).mockReturnValue(null);
    rerender(<ThreadStatsBar />);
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

    expect(statsText({ elapsed: '3m 44s', steps: 29 }, zh)).toBe('3m 44s · 29 步');
    expect(zh('threadStats.title')).toMatch(/上下文/);
  });
});
