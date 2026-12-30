// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Highlight, TaskRow } from './SidebarRows';
import type { AgentJob } from '../types';
import { expectReady, expectWaiting } from '@/test/heldRequest';

// The row the reader has open, where a test needs one to be current.
const OPEN_ROW = 'conversation-1';

const mocks = vi.hoisted(() => ({ review: vi.fn() }));
vi.mock('./useSessionReview', () => ({ useSessionReview: mocks.review }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ prefetch: vi.fn() }) }));
// jsdom never prefetches, so the anchor shows the prefetch the row asked for.
vi.mock('next/link', () => ({
  default: ({
    href,
    prefetch,
    children,
    ...props
  }: React.ComponentProps<'a'> & { prefetch?: boolean | null }) => (
    <a href={typeof href === 'string' ? href : ''} data-prefetch={String(prefetch)} {...props}>
      {children}
    </a>
  ),
}));

const JOB: AgentJob = {
  id: 'job-1',
  threadId: 'job-1',
  turnNo: 1,
  title: 'Initial request',
  state: 'done',
  conversationState: 'idle',
  repo: 'owner/repo',
  baseSha: 'abcdef1',
  branch: 'agent/job-1',
  runtime: 'claude-code',
  model: 'model',
  attempts: [],
  events: [],
  diffFiles: [],
};
beforeEach(() => mocks.review.mockReturnValue(false));
afterEach(cleanup);
describe('literal search highlighting', () => {
  it('keeps original offsets after Unicode letters whose lowercase form changes length', () => {
    const { container } = render(<Highlight text="İstanbul deploy — DEPLOY" query="deploy" />);
    expect(container.textContent).toBe('İstanbul deploy — DEPLOY');
    expect([...container.querySelectorAll('mark')].map((mark) => mark.textContent)).toEqual([
      'deploy',
      'DEPLOY',
    ]);
  });
  it('treats metacharacters and HTML as literal text', () => {
    const text = 'a.*[x](y)$^?+|\\ <img src=x>';
    const { container, rerender } = render(<Highlight text={text} query={'.*[x](y)$^?+|\\'} />);
    expect(container.textContent).toBe(text);
    expect(container.querySelector('mark')?.textContent).toBe('.*[x](y)$^?+|\\');
    rerender(<Highlight text={text} query="<img src=x>" />);
    expect(container.querySelector('mark')?.textContent).toBe('<img src=x>');
    expect(container.querySelector('img')).toBeNull();
  });
  it('preserves surrogate pairs before and within a match', () => {
    const { container } = render(<Highlight text="🚀 build 🚀 deploy" query="🚀 deploy" />);
    expect(container.textContent).toBe('🚀 build 🚀 deploy');
    expect(container.querySelector('mark')?.textContent).toBe('🚀 deploy');
  });
});

describe('conversation status in sidebar rows', () => {
  const shownRow = (job: Partial<AgentJob>, isUnread = false, activeKey: string | null = null) =>
    render(
      <TaskRow
        row={{
          key: OPEN_ROW,
          job: { ...JOB, ...job },
          jobIds: [JOB.id],
          archived: false,
          lastActivityAt: null,
        }}
        activeKey={activeKey}
        isUnread={() => isUnread}
        onRead={vi.fn()}
        archiving={null}
        pinning={null}
        deleting={null}
        onArchive={vi.fn()}
        onSetPinned={vi.fn()}
        onDelete={vi.fn()}
      />,
    );
  const marks = () => screen.queryAllByRole('img').map((mark) => mark.dataset.mark);

  it.each([
    ['failed', 'failed', 'Failed', 'failed', 'failed'],
    ['cancelled', 'idle', 'Stopped', undefined, undefined],
    ['done', 'idle', 'Done', undefined, 'unread'],
    ['needs_review', 'idle', 'Done', undefined, 'unread'],
    ['running', 'idle', 'Idle', undefined, 'unread'],
    ['cancelled', 'running', 'Running', 'running', 'running'],
    ['done', 'queued', 'Queued', 'queued', 'queued'],
  ] as const)(
    'gives %s in a %s chat (%s) at most one mark, read or not, and says the rest in words',
    (state, conversationState, label, read, unread) => {
      const view = shownRow({ state, conversationState });
      const link = () => screen.getByRole('link', { name: JOB.title });
      expect(marks()).toEqual(read ? [read] : []);
      expect(link()).toHaveAccessibleDescription(label);
      expect(link().title).toBe(`owner/repo · ${JOB.title}\n${label}`);
      view.unmount();

      shownRow({ state, conversationState }, true);
      const inProgress = conversationState === 'running' || conversationState === 'queued';
      const words = inProgress ? label : `Unread result. ${label}`;
      expect(marks()).toEqual(unread ? [unread] : []);
      expect(link()).toHaveAccessibleDescription(words);
      expect(link().title).toBe(`owner/repo · ${JOB.title}\n${words}`);
    },
  );

  it('has no mark for the finished task that is open, which is being read', () => {
    shownRow({ state: 'done', conversationState: 'idle' }, true, OPEN_ROW);
    expect(marks()).toEqual([]);
    expect(screen.getByRole('link')).toHaveAccessibleDescription('Done');
  });

  it('draws every mark in one circle with its own line, and leaves only a queued task grey', () => {
    const cases = [
      [
        { state: 'running', conversationState: 'running', signInWait: true },
        'text-status-warning-line',
      ],
      [{ state: 'failed', conversationState: 'failed' }, 'text-status-error-mark'],
      [{ state: 'done', conversationState: 'idle' }, 'text-status-success-mark'],
      [{ state: 'running', conversationState: 'running' }, 'text-status-info-mark'],
      [{ state: 'done', conversationState: 'queued' }, 'text-muted'],
    ] as const;
    const shapes = cases.map(([job, colour]) => {
      const { unmount } = shownRow(job, true);
      const drawing = screen.getByRole('img').firstElementChild!.firstElementChild!;
      expect(drawing).toHaveClass(colour);
      const [circle, line] = drawing.children;
      expect(circle).toHaveAttribute('r', '6.4');
      const shape = line.getAttribute('d');
      unmount();
      return shape;
    });
    expect(new Set(shapes).size).toBe(cases.length);
  });

  it('turns only while a task runs, and holds still under reduced motion', () => {
    shownRow({ state: 'running', conversationState: 'running' });
    const turning = screen.getByRole('img').querySelector('.animate-spin');
    expect(turning).toHaveClass('motion-reduce:animate-none');
    cleanup();
    shownRow({ state: 'done', conversationState: 'queued' });
    expect(screen.getByRole('img').querySelector('.animate-spin')).toBeNull();
  });

  describe('with the time the conversation last moved', () => {
    const NOW = Date.parse('2026-12-20T12:00:00Z');
    const MINUTE = 60_000;
    const HOUR = 60 * MINUTE;
    beforeEach(() => {
      vi.useFakeTimers({ toFake: ['Date'] });
      vi.setSystemTime(NOW);
    });
    afterEach(() => vi.useRealTimers());

    it('has no mark for a done turn that was read, and still says its state and time', () => {
      render(
        <TaskRow
          row={{
            key: 'conversation-1',
            job: { ...JOB, state: 'done', conversationState: 'idle' },
            jobIds: [JOB.id],
            archived: false,
            lastActivityAt: new Date(NOW - 3 * MINUTE).toISOString(),
          }}
          activeKey={null}
          isUnread={() => false}
          onRead={vi.fn()}
          archiving={null}
          pinning={null}
          deleting={null}
          onArchive={vi.fn()}
          onSetPinned={vi.fn()}
          onDelete={vi.fn()}
        />,
      );
      expect(screen.queryByRole('img')).not.toBeInTheDocument();
      expect(screen.getByRole('link', { name: JOB.title })).toHaveAccessibleDescription(
        'Done · 3m ago',
      );
    });

    it.each([
      ['failed', 'failed', 2 * 24 * HOUR, 'Failed · 2d ago'],
      ['running', 'running', 20_000, 'Running · just now'],
    ] as const)(
      'labels a %s turn in a %s chat with its state and time',
      (state, conversationState, age, label) => {
        render(
          <TaskRow
            row={{
              key: 'conversation-1',
              job: { ...JOB, state, conversationState },
              jobIds: [JOB.id],
              archived: false,
              lastActivityAt: new Date(NOW - age).toISOString(),
            }}
            activeKey={null}
            isUnread={() => false}
            onRead={vi.fn()}
            archiving={null}
            pinning={null}
            deleting={null}
            onArchive={vi.fn()}
            onSetPinned={vi.fn()}
            onDelete={vi.fn()}
          />,
        );
        // The name for screen readers, the tooltip for a mouse, and the
        // description the row's link is read with.
        const icon = screen.getByRole('img', { name: label });
        expect(icon).toHaveAttribute('title', label);
        expect(screen.getByRole('link', { name: JOB.title })).toHaveAccessibleDescription(label);
      },
    );
  });

  it('shows a chat whose agent waits for its owner’s sign-in as waiting, not failed', () => {
    render(
      <TaskRow
        row={{
          key: 'conversation-1',
          job: {
            ...JOB,
            state: 'failed',
            conversationState: 'failed',
            failureCause: 'subscription_sign_in_required',
          },
          jobIds: [JOB.id],
          archived: false,
          lastActivityAt: null,
        }}
        activeKey={null}
        isUnread={() => false}
        onRead={vi.fn()}
        archiving={null}
        pinning={null}
        deleting={null}
        onArchive={vi.fn()}
        onSetPinned={vi.fn()}
        onDelete={vi.fn()}
      />,
    );
    expect(
      screen
        .getByRole('img', { name: 'Waiting for sign-in' })
        .querySelector('svg.text-status-warning-line'),
    ).not.toBeNull();
    expect(screen.queryByLabelText('Failed')).not.toBeInTheDocument();
  });
});

describe('where a row keeps its marks', () => {
  const actions = {
    activeKey: null,
    isUnread: () => false,
    onRead: vi.fn(),
    archiving: null,
    pinning: null,
    deleting: null,
    onArchive: vi.fn(),
    onSetPinned: vi.fn(),
    onDelete: vi.fn(),
  };
  const row = (job: Partial<AgentJob>) => ({
    key: 'conversation-1',
    job: { ...JOB, ...job },
    jobIds: [JOB.id],
    archived: false,
    lastActivityAt: new Date(Date.now() - 3 * 3_600_000).toISOString(),
  });
  const order = (first: Element, second: Element) =>
    Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);

  it('puts the mark of a turn after the title and before the time', () => {
    render(<TaskRow row={row({ state: 'failed', conversationState: 'failed' })} {...actions} />);
    const mark = screen.getByRole('img', { name: /^Failed/ });
    expect(order(screen.getByText(JOB.title), mark)).toBe(true);
    expect(order(mark, screen.getByText('3h'))).toBe(true);
  });

  it('lines the times up in one right-aligned column of tabular numerals', () => {
    render(<TaskRow row={row({})} {...actions} />);
    expect(screen.getByText('3h')).toHaveClass('min-w-7', 'text-right', 'tabular-nums');
  });

  it('steps the title of a stopped run back, and gives it no mark', () => {
    const view = render(<TaskRow row={row({ state: 'cancelled' })} {...actions} />);
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: JOB.title })).toHaveClass('text-muted');

    view.rerender(<TaskRow row={row({ state: 'done' })} {...actions} />);
    expect(screen.getByRole('link', { name: JOB.title })).toHaveClass('text-foreground');
    view.rerender(<TaskRow row={row({ state: 'cancelled' })} {...actions} activeKey={OPEN_ROW} />);
    expect(screen.getByRole('link', { name: JOB.title })).toHaveClass('text-foreground');
  });

  it('starts a project row under its project name and a flat row at the edge', () => {
    const view = render(<TaskRow row={row({})} {...actions} />);
    expect(screen.getByRole('link')).toHaveClass('pl-[26px]');
    view.rerender(<TaskRow row={row({})} {...actions} flat />);
    expect(screen.getByRole('link')).toHaveClass('pl-2');
  });
});

describe('sessions waiting for human review', () => {
  it('keeps a selected marker visible after opening the session', () => {
    const reason = 'Waiting for your answer';
    mocks.review.mockReturnValue(true);
    const row = {
      key: 'conversation-1',
      job: {
        ...JOB,
        state: 'running' as const,
        conversationState: 'running' as const,
        threadId: 'thread-1',
        currentAttemptId: 5,
      },
      jobIds: [JOB.id],
      archived: false,
      lastActivityAt: null,
    };
    const onRead = vi.fn();
    const props = {
      row,
      activeKey: row.key,
      isUnread: () => true,
      onRead,
      archiving: null,
      pinning: null,
      deleting: null,
      onArchive: vi.fn(),
      onSetPinned: vi.fn(),
      onDelete: vi.fn(),
    };
    const { rerender } = render(<TaskRow {...props} />);
    const marker = screen.getByRole('status', { name: reason });
    expect(marker).toBeVisible();
    expect(marker).toHaveTextContent('Needs review');
    expect(marker).toHaveAttribute('title', reason);
    expect(screen.getByRole('img')).toHaveAttribute('data-mark', 'needsYou');
    expect(screen.getByRole('link', { name: JOB.title })).toHaveAccessibleDescription(reason);
    expect(screen.getByRole('link', { name: JOB.title })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByLabelText(/^Unread result/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('link', { name: JOB.title }));
    expect(onRead).toHaveBeenCalledWith(row, true);
    rerender(<TaskRow {...props} isUnread={() => false} />);
    expect(screen.getByRole('status', { name: reason })).toBeVisible();

    mocks.review.mockReturnValue(false);
    rerender(<TaskRow {...props} isUnread={() => false} />);
    expect(screen.queryByRole('status', { name: reason })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Running')).toHaveAttribute('data-mark', 'running');
  });
});

describe('conversation links', () => {
  const row = {
    key: 'conversation-1',
    job: JOB,
    jobIds: [JOB.id],
    archived: false,
    lastActivityAt: null,
  };
  const actions = {
    activeKey: null,
    isUnread: () => false,
    onRead: vi.fn(),
    archiving: null,
    pinning: null,
    deleting: null,
    onArchive: vi.fn(),
    onSetPinned: vi.fn(),
    onDelete: vi.fn(),
  };
  it.each([
    ['a project row', {}],
    ['a pinned or flat row', { flat: true }],
    ['a search result', { flat: true, search: true, query: 'request' }],
  ] as const)('opens %s without prefetching the conversation', (_kind, variant) => {
    render(<TaskRow row={row} {...actions} {...variant} />);
    const link = screen.getByRole('link');
    expect(link).toHaveAttribute('href', `/${JOB.id}`);
    expect(link).toHaveAttribute('data-prefetch', 'false');
  });
});

describe('row actions at rest', () => {
  const row = {
    key: 'conversation-1',
    job: JOB,
    jobIds: [JOB.id],
    archived: false,
    lastActivityAt: null,
  };
  const actions = {
    activeKey: null,
    isUnread: () => false,
    onRead: vi.fn(),
    archiving: null,
    pinning: null,
    deleting: null,
    onArchive: vi.fn(),
    onSetPinned: vi.fn(),
    onDelete: vi.fn(),
  };
  const pinned = { ...row, job: { ...JOB, pinnedAt: '2026-12-01T00:00:00Z' } };
  const more = () => screen.getByRole('button', { name: `More actions for ${JOB.title}` });
  const quick = (name: 'Pin task' | 'Unpin task' | 'Archive task') =>
    screen.getByRole('button', { name });
  // Tailwind's `disabled:` outranks `opacity-0`, so a bare `disabled:opacity-*` would show a
  // disabled button at rest, over the row's title.
  function shownAtRestWhenDisabled(button: HTMLElement): string[] {
    return [...button.classList].filter((name) => /^(aria-)?disabled:opacity-/.test(name));
  }

  it('has Pin, Archive and More as its buttons, hidden at rest, pinned or not', () => {
    const { rerender } = render(<TaskRow row={row} {...actions} />);
    expect(screen.getAllByRole('button')).toEqual([
      quick('Pin task'),
      quick('Archive task'),
      more(),
    ]);
    for (const button of screen.getAllByRole('button'))
      expect(button).toHaveClass(
        'opacity-0',
        'group-hover:opacity-100',
        'group-focus-within:opacity-100',
        'focus:opacity-100',
      );
    rerender(<TaskRow row={pinned} {...actions} />);
    expect(screen.getAllByRole('button')).toEqual([
      quick('Unpin task'),
      quick('Archive task'),
      more(),
    ]);
    for (const button of screen.getAllByRole('button')) expect(button).toHaveClass('opacity-0');
  });

  it('keeps Pin and Archive for the pointer: More is the row’s one tab stop after its link', () => {
    render(<TaskRow row={row} {...actions} />);
    for (const button of [quick('Pin task'), quick('Archive task')]) {
      expect(button).toHaveAttribute('tabindex', '-1');
      expect(button).toHaveAttribute('data-row-action');
      expect(button).toHaveAttribute('title', button.getAttribute('aria-label'));
      expect(button).toHaveClass('max-md:hidden', '[@media(pointer:coarse)]:hidden');
    }
    expect(more()).not.toHaveAttribute('tabindex');
    expect(more().className).not.toMatch(/hidden/);
    const box = more().parentElement!;
    expect(box).toHaveClass('absolute', 'inset-y-0', 'right-0');
    expect(box).toContainElement(quick('Pin task'));
    expect(box).toContainElement(quick('Archive task'));
    expect(screen.getByRole('link', { name: JOB.title })).not.toContainElement(box);
  });

  it('pins, unpins and archives from the row’s buttons as More’s menu does', () => {
    const onSetPinned = vi.fn();
    const onArchive = vi.fn();
    const onDelete = vi.fn();
    const handlers = { ...actions, onSetPinned, onArchive, onDelete };
    const { rerender } = render(<TaskRow row={row} {...handlers} />);
    fireEvent.click(quick('Pin task'));
    fireEvent.click(more());
    fireEvent.click(screen.getByRole('menuitem', { name: 'Pin task' }));
    expect(onSetPinned.mock.calls).toEqual([
      [row.key, JOB.id, true],
      [row.key, JOB.id, true],
    ]);

    fireEvent.click(quick('Archive task'));
    fireEvent.click(more());
    fireEvent.click(screen.getByRole('menuitem', { name: 'Archive task' }));
    expect(onArchive.mock.calls).toEqual([
      [row.key, JOB.id, JOB.title],
      [row.key, JOB.id, JOB.title],
    ]);

    onSetPinned.mockClear();
    rerender(<TaskRow row={pinned} {...handlers} />);
    fireEvent.click(quick('Unpin task'));
    fireEvent.click(more());
    fireEvent.click(screen.getByRole('menuitem', { name: 'Unpin task' }));
    expect(onSetPinned.mock.calls).toEqual([
      [row.key, JOB.id, false],
      [row.key, JOB.id, false],
    ]);
    fireEvent.click(quick('Unpin task'));
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(onDelete).not.toHaveBeenCalled();
  });

  it.each([
    ['its pin is in flight', { pinning: row.key }],
    ['its archive is in flight', { archiving: row.key }],
    ['its delete is being confirmed', { deleting: row.key }],
  ])('disables Pin and Archive, hidden at rest, while %s', (_when, busy) => {
    const onSetPinned = vi.fn();
    const onArchive = vi.fn();
    render(<TaskRow row={row} {...actions} {...busy} {...{ onSetPinned, onArchive }} />);
    for (const button of [quick('Pin task'), quick('Archive task')]) {
      expect(button).toBeDisabled();
      expect(button).toHaveClass('opacity-0', 'group-hover:disabled:opacity-60');
      expect(shownAtRestWhenDisabled(button)).toEqual([]);
      fireEvent.click(button);
    }
    expect(onSetPinned).not.toHaveBeenCalled();
    expect(onArchive).not.toHaveBeenCalled();
  });

  it('leaves Pin and Archive enabled while another row is busy, and disables an archived row’s Archive', () => {
    const { rerender } = render(
      <TaskRow row={row} {...actions} pinning="another-row" archiving="another-row" />,
    );
    expect(quick('Pin task')).toBeEnabled();
    expect(quick('Archive task')).toBeEnabled();
    rerender(<TaskRow row={{ ...row, archived: true }} {...actions} />);
    expect(quick('Pin task')).toBeEnabled();
    expect(quick('Archive task')).toBeDisabled();
  });

  it('keeps More enabled and hidden at rest while the row’s delete is being confirmed', () => {
    render(<TaskRow row={row} {...actions} deleting={row.key} />);
    expectReady(more());
    expect(more()).toHaveClass('opacity-0');
    expect(shownAtRestWhenDisabled(more())).toEqual([]);
    fireEvent.click(more());
    expect(screen.getByRole('menuitem', { name: 'Pin task' })).toBeDisabled();
    expect(screen.getByRole('menuitem', { name: 'Archive task' })).toBeDisabled();
  });

  it('keeps a busy row’s More hidden at rest', () => {
    render(<TaskRow row={row} {...actions} pinning={row.key} />);
    expect(more()).toHaveAttribute('aria-disabled', 'true');
    expect(more()).toHaveClass('opacity-0', 'group-hover:aria-disabled:opacity-60');
    expect(shownAtRestWhenDisabled(more())).toEqual([]);
  });
});

describe('a row’s title and time under its buttons', () => {
  const NOW = Date.parse('2026-12-20T12:00:00Z');
  const row = {
    key: 'conversation-1',
    job: JOB,
    jobIds: [JOB.id],
    archived: false,
    lastActivityAt: new Date(NOW - 2 * 60 * 60_000).toISOString(),
  };
  const actions = {
    activeKey: null,
    isUnread: () => true,
    onRead: vi.fn(),
    archiving: null,
    pinning: null,
    deleting: null,
    onArchive: vi.fn(),
    onSetPinned: vi.fn(),
    onDelete: vi.fn(),
  };
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(NOW);
  });
  afterEach(() => vi.useRealTimers());

  it.each([
    ['an unpinned row', null],
    ['a pinned row', '2026-12-01T00:00:00Z'],
  ])('keeps %s’s width for the title on hover: the buttons cover the time', (_kind, pinnedAt) => {
    render(<TaskRow row={{ ...row, job: { ...JOB, pinnedAt } }} {...actions} />);
    const link = screen.getByRole('link', { name: JOB.title });
    expect(link.className).not.toMatch(/group-(hover|focus-within):pr-/);
    expect(link).toHaveClass('pr-2', 'max-md:pr-12', '[@media(pointer:coarse)]:pr-12');
    // The time is hidden in place, so the title beside it does not move.
    const time = screen.getByText('2h');
    expect(time.className).toMatch(/group-hover:invisible/);
    expect(time.className).toMatch(/group-focus-within:invisible/);
    expect(time.className).not.toMatch(/group-(hover|focus-within):hidden/);
    // What runs under the three buttons fades out rather than ending at their
    // edge: clear for the 80 px they cover, solid 16 px further in.
    const content = time.parentElement!;
    expect(link).toContainElement(content);
    const fade = '[mask-image:linear-gradient(to_left,transparent_5rem,#000_6rem)]';
    expect(content).toHaveClass(
      `md:[@media(pointer:fine)]:group-hover:${fade}`,
      `md:[@media(pointer:fine)]:group-focus-within:${fade}`,
    );
  });
});

describe('permanent deletion from a row', () => {
  const row = {
    key: 'conversation-1',
    job: JOB,
    jobIds: [JOB.id],
    archived: false,
    lastActivityAt: null,
  };
  const actions = {
    activeKey: null,
    isUnread: () => false,
    onRead: vi.fn(),
    archiving: null,
    pinning: null,
    deleting: null,
    onArchive: vi.fn(),
    onSetPinned: vi.fn(),
    onDelete: vi.fn(),
  };
  const more = () => screen.getByRole('button', { name: `More actions for ${JOB.title}` });

  it('is not a button of the row: it is the destructive item of More’s menu', () => {
    const onDelete = vi.fn();
    render(<TaskRow row={row} {...actions} onDelete={onDelete} />);
    expect(
      screen.getAllByRole('button').map((button) => button.getAttribute('aria-label')),
    ).toEqual(['Pin task', 'Archive task', `More actions for ${JOB.title}`]);
    expect(more()).toHaveAttribute('aria-haspopup', 'menu');
    expect(more()).toHaveAttribute('aria-expanded', 'false');

    fireEvent.click(more());
    const menu = screen.getByRole('menu', { name: `More actions for ${JOB.title}` });
    expect(more()).toHaveAttribute('aria-expanded', 'true');
    expect(more()).toHaveAttribute('aria-controls', menu.id);
    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((item) => item.textContent),
    ).toEqual(['Pin task', 'Archive task', 'Permanently delete…']);
    expect(within(menu).getByRole('menuitem', { name: 'Pin task' })).toHaveFocus();
    const remove = within(menu).getByRole('menuitem', { name: 'Permanently delete…' });
    expect(remove).toHaveClass('text-status-error');
    expect(onDelete).not.toHaveBeenCalled();

    fireEvent.click(remove);
    expect(onDelete).toHaveBeenCalledWith(row);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(more()).toHaveFocus();
  });

  it('opens from the keyboard, closes on Escape, and keeps its keys from the row', () => {
    const onKeyDown = vi.fn();
    const onDelete = vi.fn();
    render(<TaskRow row={row} {...actions} onDelete={onDelete} reorderProps={{ onKeyDown }} />);
    more().focus();
    fireEvent.keyDown(more(), { key: 'ArrowUp' });
    const remove = screen.getByRole('menuitem', { name: 'Permanently delete…' });
    expect(remove).toHaveFocus();
    fireEvent.keyDown(remove, { key: 'ArrowDown' });
    const pin = screen.getByRole('menuitem', { name: 'Pin task' });
    expect(pin).toHaveFocus();
    fireEvent.keyDown(pin, { key: 'ArrowUp', altKey: true });
    expect(onKeyDown).not.toHaveBeenCalled();
    expect(remove).toHaveFocus();

    fireEvent.keyDown(remove, { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(more()).toHaveFocus();
    expect(onDelete).not.toHaveBeenCalled();
  });

  it('does not open while the row is archiving or pinning, and shows the row busy then', () => {
    const { container, rerender } = render(<TaskRow row={row} {...actions} />);
    const rowBox = container.firstElementChild as HTMLElement;
    const content = screen.getByRole('link').firstElementChild as HTMLElement;
    expect(rowBox).toHaveAttribute('aria-busy', 'false');
    expect(content).toHaveClass('group-aria-busy:ui-pulse');
    expect(rowBox).toHaveClass('group');
    more().focus();
    for (const busy of [{ archiving: row.key }, { pinning: row.key }]) {
      rerender(<TaskRow row={row} {...actions} {...busy} />);
      expectWaiting(more());
      fireEvent.keyDown(more(), { key: 'ArrowDown' });
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
      expect(rowBox).toHaveAttribute('aria-busy', 'true');
    }
    rerender(<TaskRow row={row} {...actions} pinning="another-row" />);
    expect(rowBox).toHaveAttribute('aria-busy', 'false');
  });
});
