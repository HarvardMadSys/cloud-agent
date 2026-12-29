// @vitest-environment jsdom
import { act, render } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  UI_DURATION_EXIT_MS,
  UI_DURATION_FAST_MS,
  UI_DURATION_SMOOTH_MS,
  UI_EASE,
  UI_SPRING_SMOOTH,
} from '@/lib/motion';
import { useFlipRows } from '@/lib/useFlipRows';

// jsdom lays nothing out, so each row's place is given here: rows are 30px
// tall, one under another, in the order they are in their holder.
const ROW = 30;

function layout() {
  const top = (element: HTMLElement): number => {
    const siblings = [...(element.parentElement?.children ?? [])].filter(
      (child) => !child.hasAttribute('data-exit-ghost'),
    );
    let above = 0;
    for (const sibling of siblings) {
      if (sibling === element) break;
      above += height(sibling as HTMLElement);
    }
    return above;
  };
  const height = (element: HTMLElement): number =>
    element.children.length
      ? [...element.children].reduce((sum, child) => sum + height(child as HTMLElement), 0)
      : ROW;
  vi.spyOn(HTMLElement.prototype, 'offsetTop', 'get').mockImplementation(function (
    this: HTMLElement,
  ) {
    return top(this);
  });
  vi.spyOn(HTMLElement.prototype, 'offsetLeft', 'get').mockReturnValue(0);
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(200);
  vi.spyOn(HTMLElement.prototype, 'offsetParent', 'get').mockImplementation(function (
    this: HTMLElement,
  ) {
    return this.parentElement;
  });
}

interface Started {
  element: Element;
  frames: Keyframe[];
  timing: KeyframeEffectOptions;
}

function browser({ reduced = false } = {}) {
  const started: Started[] = [];
  Element.prototype.animate = function (this: Element, frames: Keyframe[], timing: unknown) {
    started.push({ element: this, frames, timing: timing as KeyframeEffectOptions });
    return {
      playState: 'finished',
      cancel: vi.fn(),
      finished: new Promise<void>(() => {}),
    } as unknown as Animation;
  } as unknown as Element['animate'];
  window.matchMedia = vi.fn(() => ({ matches: reduced })) as unknown as typeof window.matchMedia;
  return started;
}

type Item = string | { project: string; tasks: string[] };

function List({ items, enabled = true }: { items: Item[]; enabled?: boolean }) {
  const list = useRef<HTMLDivElement>(null);
  useFlipRows(list, enabled);
  return (
    <div ref={list} data-testid="list">
      {items.map((item) =>
        typeof item === 'string' ? (
          <div key={item} data-flip-key={item}>
            {item}
          </div>
        ) : (
          <div key={item.project} data-flip-key={item.project}>
            {item.tasks.map((task) => (
              <div key={task} data-flip-key={task}>
                {task}
              </div>
            ))}
          </div>
        ),
      )}
    </div>
  );
}

/** Let the observer's callback, a microtask, run. */
const followed = () => act(async () => {});

const slides = (started: Started[]) =>
  started
    .filter(({ frames }) => 'transform' in frames[0])
    .map(
      ({ element, frames }) => `${element.getAttribute('data-flip-key')} ${frames[0].transform}`,
    );

function Projects({
  open,
  tasks = ['t1', 't2', 't3', 't4', 't5'],
}: {
  open: boolean;
  tasks?: string[];
}) {
  const list = useRef<HTMLDivElement>(null);
  useFlipRows(list);
  return (
    <div ref={list} data-testid="list">
      <div data-flip-key="p1">
        <h2>p1</h2>
        {open && (
          <div data-flip-group="g1">
            {tasks.map((task) => (
              <div key={task} data-flip-key={task}>
                {task}
              </div>
            ))}
          </div>
        )}
      </div>
      <div data-flip-key="p2">p2</div>
    </div>
  );
}

/** A row with rows under it, all in one list, as tasks and their forks are. */
function Tree({ rows }: { rows: [key: string, under?: string][] }) {
  const list = useRef<HTMLDivElement>(null);
  useFlipRows(list);
  return (
    <div ref={list}>
      {rows.map(([key, under]) => (
        <div key={key} data-flip-key={key} data-flip-under={under}>
          {key}
        </div>
      ))}
    </div>
  );
}

describe('useFlipRows', () => {
  const animate = Element.prototype.animate;
  const matchMedia = window.matchMedia;

  beforeEach(() => layout());

  afterEach(() => {
    vi.restoreAllMocks();
    Element.prototype.animate = animate;
    window.matchMedia = matchMedia;
    document.body.innerHTML = '';
  });

  it('slides each row from where it was to where a reorder puts it', async () => {
    const started = browser();
    const { rerender } = render(<List items={['a', 'b', 'c']} />);
    expect(started).toEqual([]);

    rerender(<List items={['c', 'a', 'b']} />);
    await followed();

    expect(slides(started).sort()).toEqual([
      'a translateY(-30px)',
      'b translateY(-30px)',
      'c translateY(60px)',
    ]);
    for (const { frames, timing } of started) {
      // At rest: `0` and `0px` are the same place.
      expect(frames[1]).toEqual({ transform: expect.stringMatching(/^translateY\(0(px)?\)$/) });
      // Nothing is left on the row: its menu is placed against the window.
      expect(timing).toEqual({
        duration: UI_DURATION_SMOOTH_MS,
        easing: UI_SPRING_SMOOTH,
        fill: 'none',
      });
    }
  });

  it('closes the gap under a row that left, and fades a copy of it out where it was', async () => {
    const started = browser();
    const { rerender, getByTestId } = render(<List items={['a', 'b', 'c']} />);

    rerender(<List items={['a', 'c']} />);
    await followed();

    expect(slides(started)).toEqual(['c translateY(30px)']);
    const copy = getByTestId('list').querySelector<HTMLElement>('[data-exit-ghost]')!;
    expect(copy.textContent).toBe('b');
    expect(copy.style.position).toBe('absolute');
    expect(copy.style.top).toBe('30px');
    expect(copy.hasAttribute('inert')).toBe(true);
    // The copy is not a row: it would otherwise be followed as one.
    expect(copy.hasAttribute('data-flip-key')).toBe(false);
    const fade = started.find(({ element }) => element === copy)!;
    expect(fade.frames).toEqual([{ opacity: 1 }, { opacity: 0 }]);
    expect(fade.timing).toMatchObject({ duration: UI_DURATION_EXIT_MS, easing: UI_EASE });
  });

  it('fades in a row that joins, and moves the rows it pushes down', async () => {
    const started = browser();
    const { rerender } = render(<List items={['a', 'b']} />);

    rerender(<List items={['new', 'a', 'b']} />);
    await followed();

    expect(slides(started).sort()).toEqual(['a translateY(-30px)', 'b translateY(-30px)']);
    const fade = started.find(({ frames }) => 'opacity' in frames[0])!;
    expect(fade.element.getAttribute('data-flip-key')).toBe('new');
    expect(fade.frames).toEqual([{ opacity: 0 }, { opacity: 1 }]);
  });

  it('carries a project’s tasks with it, and follows a task pinned out of its project', async () => {
    const started = browser();
    const { rerender } = render(
      <List
        items={[
          { project: 'p1', tasks: ['t1', 't2'] },
          { project: 'p2', tasks: ['t3'] },
        ]}
      />,
    );

    // The projects change places: each moves once, and their tasks not again.
    rerender(
      <List
        items={[
          { project: 'p2', tasks: ['t3'] },
          { project: 'p1', tasks: ['t1', 't2'] },
        ]}
      />,
    );
    await followed();
    expect(slides(started).sort()).toEqual(['p1 translateY(-30px)', 'p2 translateY(60px)']);

    // t2 is pinned: it leaves its project for the top of the list, and is
    // drawn from where it was, 60px down. Both projects move down by its row.
    started.length = 0;
    rerender(
      <List items={['t2', { project: 'p2', tasks: ['t3'] }, { project: 'p1', tasks: ['t1'] }]} />,
    );
    await followed();
    expect(slides(started).sort()).toEqual([
      'p1 translateY(-30px)',
      'p2 translateY(-30px)',
      't2 translateY(60px)',
    ]);
  });

  it('opens and closes a group as one, however many rows it has, and moves what is below', async () => {
    const started = browser();
    const { rerender, getByTestId } = render(<Projects open={false} />);

    rerender(<Projects open />);
    await followed();
    const group = getByTestId('list').querySelector('[data-flip-group]');
    const fades = () => started.filter(({ frames }) => 'opacity' in frames[0]);
    expect(fades().map(({ element }) => element)).toEqual([group]);
    expect(slides(started)).toContain('p2 translateY(-150px)');
    // The heading it was opened from holds its place.
    expect(slides(started).some((slide) => slide.startsWith('p1'))).toBe(false);

    started.length = 0;
    rerender(<Projects open={false} />);
    await followed();
    const copy = getByTestId('list').querySelector<HTMLElement>('[data-exit-ghost]')!;
    expect(fades().map(({ element }) => element)).toEqual([copy]);
    expect(copy.style.top).toBe('30px');
    expect(copy.querySelector('[data-flip-key]')).toBeNull();
    expect(slides(started)).toEqual(['p2 translateY(150px)']);
  });

  it('fades every row one fold hides or shows, and none of as many that are unrelated', async () => {
    const faded = (started: Started[]) =>
      started
        .filter(({ frames }) => 'opacity' in frames[0])
        .map(({ element }) => element.textContent);
    const forks: [string, string][] = [
      ['f1', 'top'],
      ['f2', 'f1'],
      ['f3', 'f2'],
      ['f4', 'top'],
    ];
    const started = browser();
    const { rerender } = render(<Tree rows={[['top'], ...forks, ['below']]} />);
    rerender(<Tree rows={[['top'], ['below']]} />);
    await followed();
    expect(faded(started)).toEqual(['f1', 'f2', 'f3', 'f4']);
    expect(slides(started)).toEqual(['below translateY(120px)']);

    started.length = 0;
    rerender(<Tree rows={[['top'], ...forks, ['below']]} />);
    await followed();
    expect(faded(started)).toEqual(['f1', 'f2', 'f3', 'f4']);
    expect(slides(started)).toEqual(['below translateY(-120px)']);

    started.length = 0;
    rerender(<Tree rows={[['top'], ['f1', 'top'], ['f2', 'f1'], ['f4', 'below'], ['below']]} />);
    rerender(<Tree rows={[['top'], ...forks, ['n1'], ['n2'], ['n3'], ['n4'], ['below']]} />);
    await followed();
    expect(faded(started)).toEqual([]);
  });

  it('slides everything down with a list that got shorter while scrolled to its end', async () => {
    const started = browser();
    const { rerender, getByTestId } = render(<Projects open />);
    const list = getByTestId('list');
    let scrollTop = 0;
    let scrollHeight = 210;
    Object.defineProperties(list, {
      clientHeight: { value: 100 },
      scrollHeight: { get: () => scrollHeight },
      scrollTop: { get: () => Math.min(scrollTop, scrollHeight - 100) },
    });
    scrollTop = 60;
    list.dispatchEvent(new Event('scroll'));

    // 150px shorter: the browser can scroll no further than the top.
    scrollHeight = 100;
    rerender(<Projects open={false} />);
    await followed();

    // The heading is drawn from where it was on screen, and so is the copy of its rows.
    expect(slides(started)).toContain('p1 translateY(-60px)');
    const copy = list.querySelector<HTMLElement>('[data-exit-ghost]')!;
    expect(copy.style.top).toBe('-30px');
    const below = slides(started).find((slide) => slide.startsWith('p2'))!;
    // It was below the 100px in view, so it comes from that edge to its place at 30px.
    expect(below).toBe('p2 translateY(70px)');
  });

  it('fades in the rows an open group loads, and only fades a group with reduced motion', async () => {
    const started = browser();
    const first = render(<Projects open tasks={[]} />);
    first.rerender(<Projects open />);
    await followed();
    expect(started.filter(({ frames }) => 'opacity' in frames[0])).toHaveLength(5);
    first.unmount();

    // The open task's row is there before the project's rows are read.
    started.length = 0;
    const selected = render(<Projects open tasks={['t3']} />);
    selected.rerender(<Projects open />);
    await followed();
    const faded = started.filter(({ frames }) => 'opacity' in frames[0]);
    expect(faded.map(({ element }) => element.textContent)).toEqual(['t1', 't2', 't4', 't5']);
    selected.unmount();

    const reduced = browser({ reduced: true });
    const second = render(<Projects open />);
    second.rerender(<Projects open={false} />);
    await followed();
    expect(slides(reduced)).toEqual([]);
    expect(reduced.map(({ timing }) => timing.duration)).toEqual([UI_DURATION_FAST_MS]);
  });

  it('leaves a row whose menu is open where it is', async () => {
    const started = browser();
    const { rerender, getByText } = render(<List items={['a', 'b']} />);
    const more = document.createElement('button');
    more.setAttribute('aria-haspopup', 'menu');
    more.setAttribute('aria-expanded', 'true');
    getByText('a').append(more);
    await followed();
    started.length = 0;

    rerender(<List items={['b', 'a']} />);
    await followed();

    expect(slides(started)).toEqual(['b translateY(30px)']);
  });

  it('moves nothing when most of the list changes at once', async () => {
    const started = browser();
    const many = Array.from({ length: 60 }, (_, index) => `row-${index}`);
    const { rerender } = render(<List items={many} />);

    rerender(<List items={[...many].reverse()} />);
    await followed();

    expect(started).toEqual([]);
  });

  it('moves nothing with reduced motion, while it is off, or without Web Animations', async () => {
    const reduced = browser({ reduced: true });
    const first = render(<List items={['a', 'b']} />);
    first.rerender(<List items={['b', 'a']} />);
    await followed();
    expect(reduced).toEqual([]);
    first.unmount();

    const off = browser();
    const second = render(<List items={['a', 'b']} enabled={false} />);
    second.rerender(<List items={['b', 'a']} enabled={false} />);
    await followed();
    expect(off).toEqual([]);
    second.unmount();

    Element.prototype.animate = animate;
    const third = render(<List items={['a', 'b']} />);
    third.rerender(<List items={['b', 'a']} />);
    await followed();
    expect(document.querySelector('[data-exit-ghost]')).toBeNull();
  });
});
