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
  it('presents each suggestion with its reason and a concrete next action', () => {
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
  });

  it('explains when suggestions become available when there are none', () => {
    render(panel({ view: { ...view, suggestions: [] } }));

    expect(
      screen.getByText('Suggestions will appear when your activity provides enough context.'),
    ).toBeVisible();
    expect(
      screen.queryByRole('heading', { name: view.suggestions[0].title }),
    ).not.toBeInTheDocument();
    expect(screen.getByText('How your avatar is generated')).toBeVisible();
  });

  it('announces loading and offers a retry after failure before displaying recovered suggestions', () => {
    const onRetry = vi.fn();
    const rendered = render(panel({ view: null, loading: true, onRetry }));

    expect(screen.getByRole('status')).toHaveTextContent('Loading your suggestions…');
    expect(screen.queryByText(/Suggestions will appear/)).not.toBeInTheDocument();
    expect(screen.getByText('How your avatar is generated')).toBeVisible();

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
  });

  it('opens and closes the avatar guide with its native disclosure and explains all seven work areas', () => {
    render(panel());

    const summary = screen.getByText('How your avatar is generated');
    const guide = summary.closest('details')!;
    const generation = within(guide).getByText(
      /Pokémon avatar is assembled from layered illustrated shapes/,
    );
    expect(summary.tagName).toBe('SUMMARY');
    expect(guide).not.toHaveAttribute('open');
    expect(generation).not.toBeVisible();

    fireEvent.click(summary);
    expect(guide).toHaveAttribute('open');
    expect(generation).toBeVisible();
    expect(generation).toHaveTextContent(
      'English keywords in up to your 50 most recent eligible requests across projects.',
    );
    expect(within(guide).getByText('Your Pokémon companion')).toBeVisible();
    expect(
      within(guide).getByText(
        /Pikachu, Bulbasaur, Charmander, Squirtle, Eevee, Gengar, or Jigglypuff/,
      ),
    ).toHaveTextContent(
      'Silhouette, ears, tail, and face are layered together; familiar Pokémon colors stay the same.',
    );
    expect(within(guide).getByText('Habitat palette')).toBeVisible();
    expect(within(guide).getByText(/backdrop, halo, and platform take their colors/)).toBeVisible();
    expect(within(guide).getByText('Work orbit')).toBeVisible();
    expect(within(guide).getByText(/The largest badge at the top right/)).toHaveTextContent(
      'They describe topics, not skill levels or achievements.',
    );
    expect(within(guide).getByText(/The largest badge at the top right/)).toHaveTextContent(
      'the left badge shows the second. Smaller badges below show the rest of your recent mix.',
    );
    expect(
      within(guide).getByText(/account-specific default habitat with decorative details/),
    ).toBeVisible();
    expect(
      within(guide).getByText(/worked out from your latest requests each time/),
    ).toHaveTextContent(
      'Nothing is stored, and memory settings do not affect them; your companion, pose and expression never change.',
    );

    const legend = within(guide).getByRole('list');
    expect(
      within(legend)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([
      'Code brackets · Blue · Backend and APIs',
      'Window · Rose · Frontend and UI',
      'Checkmark · Green · Testing',
      'Bug · Gold · Reliability and debugging',
      'Shield · Violet · Security',
      'Database · Teal · Data and storage',
      'Cloud · Peach · Deployment and infrastructure',
    ]);
    expect(legend).toBeVisible();

    fireEvent.click(summary);
    expect(guide).not.toHaveAttribute('open');
    expect(generation).not.toBeVisible();
  });

  it('translates the suggestion context and avatar guide into Chinese', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(panel());

    expect(screen.getByRole('region', { name: '下一次请求的改进建议' })).toBeVisible();

    const summary = screen.getByText('头像是如何生成的');
    fireEvent.click(summary);
    const guide = summary.closest('details')!;
    expect(guide).toHaveAttribute('open');
    expect(within(guide).getByText(/最近最多 50 条符合条件的请求进行英文关键词匹配/)).toBeVisible();
    expect(within(guide).getByText('你的宝可梦伙伴')).toBeVisible();
    expect(
      within(guide).getByText(/皮卡丘、妙蛙种子、小火龙、杰尼龟、伊布、耿鬼或胖丁/),
    ).toHaveTextContent('轮廓、耳朵、尾巴与面容逐层组合，保留宝可梦熟悉的配色。');
    expect(within(guide).getByText('栖息地配色')).toBeVisible();
    expect(within(guide).getByText('工作徽章轨道')).toBeVisible();
    expect(within(guide).getByText('默认栖息地')).toBeVisible();
    expect(within(guide).getByText(/每次打开页面时根据你最近的请求计算/)).toHaveTextContent(
      '不会保存，也不受记忆设置影响；宝可梦及其姿态与表情始终不变。',
    );
    expect(within(guide).getByRole('heading', { name: '工作领域的配色与徽章' })).toBeVisible();
    expect(
      within(guide)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([
      '代码括号 · 蓝色 · 后端与 API',
      '窗口 · 玫瑰色 · 前端与界面',
      '对勾 · 绿色 · 测试',
      '虫子 · 金色 · 可靠性与调试',
      '盾牌 · 紫色 · 安全',
      '数据库 · 青色 · 数据与存储',
      '云朵 · 桃色 · 部署与基础设施',
    ]);
  });

  it('provides translated loading, retry, and empty guidance for Chinese readers', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const onRetry = vi.fn();
    const rendered = render(panel({ view: null, loading: true, onRetry }));
    expect(screen.getByRole('status')).toHaveTextContent('正在加载建议…');

    rendered.rerender(panel({ view: null, error: true, onRetry }));
    expect(screen.getByRole('status')).toHaveTextContent('无法加载建议，你仍然可以开始任务。');
    fireEvent.click(screen.getByRole('button', { name: '重试建议' }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    rendered.rerender(panel({ view: { ...view, suggestions: [] }, onRetry }));
    expect(screen.getByText('当任务活动提供足够背景时，系统会生成建议。')).toBeVisible();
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
