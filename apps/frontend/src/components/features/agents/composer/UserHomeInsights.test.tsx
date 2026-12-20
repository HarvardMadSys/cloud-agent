// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { WorkInsights } from '@/lib/api/insights';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { UserHomeInsights } from './UserHomeInsights';

// Chinese loads on demand, and these tests read it synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

const view: WorkInsights = {
  avatar: { data_url: 'data:image/svg+xml,<svg></svg>', style: 'illustrated' },
  focus_areas: [],
  suggestions: [
    {
      id: 'validation',
      title: 'Include a validation command',
      reason: 'Recent requests often need test fixes.',
      action: 'Add the expected test command to your next request.',
      count: 2,
    },
  ],
};

function panel(overrides: Partial<ComponentProps<typeof UserHomeInsights>> = {}) {
  return (
    <LocaleProvider>
      <UserHomeInsights
        view={view}
        loading={false}
        error={false}
        onRetry={vi.fn()}
        {...overrides}
      />
    </LocaleProvider>
  );
}

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
});
afterEach(cleanup);

describe('homepage user insights', () => {
  it('presents each suggestion with its reason and a concrete next action, and no avatar guide', () => {
    render(panel());

    const region = screen.getByRole('region', { name: 'Suggestions for your next request' });
    const suggestion = within(region)
      .getByRole('heading', { name: view.suggestions[0].title })
      .closest('li')!;
    expect(
      within(suggestion).getByRole('heading', { name: view.suggestions[0].title }),
    ).toBeVisible();
    expect(within(suggestion).getByText(view.suggestions[0].reason)).toBeVisible();
    expect(within(suggestion).getByText(view.suggestions[0].action)).toBeVisible();
    // Suggestions are not memory: nothing here links to or depends on memory settings.
    expect(within(region).queryByRole('link')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry suggestions' })).not.toBeInTheDocument();

    // How the avatar is made is explained under My Settings › Profile
    // (`AvatarGuide.test.tsx`), not on New task.
    expect(screen.queryByText('How your avatar is generated')).not.toBeInTheDocument();
    expect(document.querySelector('details')).toBeNull();
  });

  it('announces loading, offers a retry after failure, then displays recovered suggestions or explains when there are none', () => {
    const onRetry = vi.fn();
    const rendered = render(panel({ view: null, loading: true, onRetry }));

    expect(screen.getByRole('status')).toHaveTextContent('Loading your suggestions…');
    expect(screen.queryByText(/Suggestions will appear/)).not.toBeInTheDocument();

    rendered.rerender(panel({ view: null, error: true, onRetry }));
    expect(screen.getByRole('status')).toHaveTextContent(
      'Could not load your suggestions. You can still start a task.',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Retry suggestions' }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    rendered.rerender(panel({ onRetry }));
    expect(screen.getByText(view.suggestions[0].action)).toBeVisible();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry suggestions' })).not.toBeInTheDocument();

    rendered.rerender(panel({ view: { ...view, suggestions: [] }, onRetry }));
    expect(
      screen.getByText('Suggestions will appear when your activity provides enough context.'),
    ).toBeVisible();
    expect(
      screen.queryByRole('heading', { name: view.suggestions[0].title }),
    ).not.toBeInTheDocument();
  });
});

describe('the suggestions the server makes, in Chinese', () => {
  // The server words them in English; the page words the ones it knows.
  const known: WorkInsights = {
    ...view,
    suggestions: [
      {
        id: 'acceptance-checks',
        title: 'Make success explicit',
        reason: '1 recent change request did not include clear success checks.',
        action: 'Include the expected behavior and one edge case in your next change request.',
        count: 1,
      },
      {
        id: 'review-scope',
        title: 'Give reviews a clear scope',
        reason: 'You requested reviews or audits in 3 recent messages.',
        action: 'Name the files or pull request and the risks you want the review to examine.',
        count: 3,
      },
    ],
  };

  it('gives each one its title, its count and its next step in Chinese', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(panel({ view: known }));

    const region = screen.getByRole('region', { name: '下一次请求的改进建议' });
    const card = (title: string) =>
      within(region).getByRole('heading', { name: title }).closest('li')?.textContent;
    expect(card('把成功标准说清楚')).toBe(
      '把成功标准说清楚' +
        '最近 1 个修改请求没有写清成功标准。' +
        '在下一个修改请求里写明预期行为，以及一个边界情况。',
    );
    expect(card('明确审查范围')).toBe(
      '明确审查范围' +
        '你在最近 3 条消息中请求了审查或审计。' +
        '写明要审查的文件或 PR，以及希望审查关注的风险。',
    );
  });

  it('keeps the server’s words for one it does not know', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(panel());
    expect(screen.getByRole('heading', { name: view.suggestions[0].title })).toBeVisible();
    expect(screen.getByText(view.suggestions[0].reason)).toBeVisible();
  });
});
