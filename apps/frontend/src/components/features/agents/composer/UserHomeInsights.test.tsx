// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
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
        onUse={vi.fn()}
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
  // One line each: a chip with the suggestion's title, which starts that part
  // of the request in the task box. Its reason and next action describe it,
  // and show in a note under the chips once it is pointed at, focused or
  // pressed. They were cards of two grey paragraphs below the fold.
  it('presents each suggestion as a chip that starts it in the task box, and no avatar guide', () => {
    const onUse = vi.fn();
    render(panel({ onUse }));

    const region = screen.getByRole('region', { name: 'Suggestions for your next request' });
    const chip = within(region).getByRole('button', { name: view.suggestions[0].title });
    expect(chip).toBeVisible();
    expect(chip).toHaveAccessibleDescription(
      `${view.suggestions[0].reason} ${view.suggestions[0].action}`,
    );
    const note = () =>
      within(region)
        .queryAllByText(view.suggestions[0].reason, { exact: false })
        .filter((element) => element.tagName === 'P');
    expect(note()).toEqual([]);
    // The page does not know this one: its title starts the line.
    fireEvent.click(chip);
    expect(onUse).toHaveBeenCalledWith('Include a validation command: ');
    // Pressed, as on a touch screen with no hover, it says why under the chips.
    expect(note()).toHaveLength(1);
    expect(note()[0]).toBeVisible();
    expect(note()[0]).toHaveTextContent(
      `${view.suggestions[0].reason} ${view.suggestions[0].action}`,
    );
    // Suggestions are not memory: nothing here links to or depends on memory settings.
    expect(within(region).queryByRole('link')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry suggestions' })).not.toBeInTheDocument();

    // How the avatar is made is explained under My Settings › Profile
    // (`AvatarGuide.test.tsx`), not on New task.
    expect(screen.queryByText('How your avatar is generated')).not.toBeInTheDocument();
    expect(document.querySelector('details')).toBeNull();
  });

  it('announces loading without drawing it, offers a retry after failure, then displays recovered suggestions, and draws nothing when there are none', () => {
    const onRetry = vi.fn();
    const rendered = render(panel({ view: null, loading: true, onRetry }));

    // For a screen reader alone: nothing is drawn while they load.
    expect(screen.getByRole('status')).toHaveTextContent('Loading your suggestions…');
    expect(screen.getByRole('status')).toHaveClass('sr-only');
    expect(screen.getByRole('heading', { level: 2 })).toHaveClass('sr-only');

    rendered.rerender(panel({ view: null, error: true, onRetry }));
    expect(screen.getByRole('status')).toHaveTextContent(
      'Could not load your suggestions. You can still start a task.',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Retry suggestions' }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    rendered.rerender(panel({ onRetry }));
    expect(screen.getByRole('button', { name: view.suggestions[0].title })).toBeVisible();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry suggestions' })).not.toBeInTheDocument();

    rendered.rerender(panel({ view: { ...view, suggestions: [] }, onRetry }));
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    expect(rendered.container).toHaveTextContent('');
  });

  // The pane centres the column above, so the room the chips take is kept
  // for someone whose suggestions are still to come, or are none.
  it('keeps its room, with nothing drawn in it, where the page asks', () => {
    const { container } = render(panel({ view: { ...view, suggestions: [] }, reserve: true }));
    // Room only: no region is named, so no empty landmark is announced.
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    const room = container.firstElementChild;
    expect(room).toHaveClass('min-h-[78px]');
    expect(room).toHaveAttribute('aria-hidden', 'true');
    expect(room).toBeEmptyDOMElement();
  });

  it('lets focus that moves on replace the advice of a chip pressed from the keyboard', () => {
    const other = { ...view.suggestions[0], id: 'other', title: 'Another suggestion' };
    const two = [view.suggestions[0], { ...other, action: 'Do the other thing.' }];
    render(panel({ view: { ...view, suggestions: two } }));
    const [first, second] = two.map((suggestion) =>
      screen.getByRole('button', { name: suggestion.title }),
    );
    const note = () => document.querySelector('[data-suggestion-note]')?.textContent;
    fireEvent.focus(first);
    fireEvent.click(first);
    const pressed = note();
    fireEvent.blur(first);
    fireEvent.focus(second);
    expect(note()).not.toBe(pressed);
  });

  // A pointer crossing the chips passes each in less than the note's delay.
  it('waits for the pointer to rest before it changes the note, where the note fades', () => {
    vi.useFakeTimers();
    const [animate, matchMedia] = [Element.prototype.animate, window.matchMedia];
    Element.prototype.animate = vi.fn(() => ({
      finished: new Promise(() => {}),
      cancel: () => {},
    })) as unknown as Element['animate'];
    window.matchMedia = vi.fn(() => ({ matches: false })) as unknown as typeof window.matchMedia;
    try {
      const two = [
        view.suggestions[0],
        { ...view.suggestions[0], id: 'other', title: 'Another', action: 'Do the other thing.' },
      ];
      render(panel({ view: { ...view, suggestions: two } }));
      const note = () => document.querySelector('[data-suggestion-note]')?.textContent;
      const rest = note();
      const [first, second] = two.map(({ title }) => screen.getByRole('button', { name: title }));
      fireEvent.pointerEnter(first);
      act(() => vi.advanceTimersByTime(40));
      fireEvent.pointerEnter(second);
      act(() => vi.advanceTimersByTime(40));
      expect(note()).toBe(rest);
      act(() => vi.advanceTimersByTime(20));
      expect(note()).toContain('Do the other thing.');
    } finally {
      vi.useRealTimers();
      Element.prototype.animate = animate;
      window.matchMedia = matchMedia;
    }
  });

  it('offers no chip while the task box takes nothing', () => {
    const onUse = vi.fn();
    render(panel({ onUse, disabled: true }));
    const chip = screen.getByRole('button', { name: view.suggestions[0].title });
    expect(chip).toBeDisabled();
    fireEvent.click(chip);
    expect(onUse).not.toHaveBeenCalled();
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

  it('gives each one its title, its count, its next step and its opening words in Chinese', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const onUse = vi.fn();
    render(panel({ view: known, onUse }));

    const region = screen.getByRole('region', { name: '下一次请求的改进建议' });
    const success = within(region).getByRole('button', { name: '把成功标准说清楚' });
    expect(success).toHaveAccessibleDescription(
      '最近 1 个修改请求没有写清成功标准。' + '在下一个修改请求里写明预期行为，以及一个边界情况。',
    );
    const scope = within(region).getByRole('button', { name: '明确审查范围' });
    expect(scope).toHaveAccessibleDescription(
      '你在最近 3 条消息中请求了审查或审计。' + '写明要审查的文件或 PR，以及希望审查关注的风险。',
    );
    fireEvent.click(success);
    fireEvent.click(scope);
    expect(onUse.mock.calls).toEqual([['预期行为：'], ['审查范围：']]);
  });

  // One note, for the chip last pointed at or focused, whatever the pointer.
  it('notes why under the chips for the one last pointed at or focused', () => {
    render(panel({ view: known }));
    const region = screen.getByRole('region', { name: 'Suggestions for your next request' });
    const chips = within(region).getAllByRole('button');
    const why = chips.map(
      (chip) => document.getElementById(chip.getAttribute('aria-describedby')!)!.textContent,
    );
    const notes = () =>
      [...region.querySelectorAll('[data-suggestion-note]')].map((element) => element.textContent);
    // One line, always there, so nothing under it moves: where they come from.
    const source = 'Suggested from your recent requests';
    expect(notes()).toEqual([source]);
    fireEvent.focus(chips[0]);
    expect(notes()).toEqual([why[0]]);
    // The pointer's chip comes before the focused one.
    fireEvent.pointerEnter(chips[1]);
    expect(notes()).toEqual([why[1]]);
    expect(why[1]).toContain('3 recent messages');
    // A mouse that leaves takes its chip's advice with it; focus keeps its own.
    fireEvent.pointerLeave(chips[1].closest('div')!, { pointerType: 'mouse' });
    expect(notes()).toEqual([why[0]]);
    fireEvent.blur(chips[0]);
    expect(notes()).toEqual([source]);
    // A finger's press stays: a touch screen has no hover to show it again.
    fireEvent.pointerEnter(chips[1]);
    fireEvent.pointerLeave(chips[1].closest('div')!, { pointerType: 'touch' });
    expect(notes()).toEqual([why[1]]);
  });

  it('says where the suggestions come from in Chinese', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(panel({ view: known }));
    expect(document.querySelector('[data-suggestion-note]')).toHaveTextContent(
      '根据你最近的请求给出的建议',
    );
  });

  it('gives each one it knows its own opening words in English', () => {
    const onUse = vi.fn();
    render(
      panel({
        onUse,
        view: {
          ...view,
          suggestions: ['acceptance-checks', 'verification', 'reproduction', 'review-scope'].map(
            (id) => ({ id, title: id, reason: '', action: '', count: 2 }),
          ),
        },
      }),
    );
    for (const name of [
      'Make success explicit',
      'Ask for verification',
      'Include a failure reproduction',
      'Give reviews a clear scope',
    ]) {
      fireEvent.click(screen.getByRole('button', { name }));
    }
    expect(onUse.mock.calls).toEqual([
      ['Expected behavior: '],
      ['Verify with: '],
      ['Steps to reproduce: '],
      ['Review scope: '],
    ]);
  });

  it('keeps the server’s words for one it does not know', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const onUse = vi.fn();
    render(panel({ onUse }));
    const chip = screen.getByRole('button', { name: view.suggestions[0].title });
    expect(chip).toHaveAccessibleDescription(
      `${view.suggestions[0].reason}${view.suggestions[0].action}`,
    );
    fireEvent.click(chip);
    expect(onUse).toHaveBeenCalledWith(`${view.suggestions[0].title}：`);
  });
});
