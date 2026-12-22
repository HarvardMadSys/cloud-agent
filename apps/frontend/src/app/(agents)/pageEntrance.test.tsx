// @vitest-environment jsdom
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { showTurn } from '@/components/features/agents/conversation/turnAddress';
import {
  openSection,
  provideSectionNavigation,
  settleSectionOpening,
} from '@/components/features/agents/sectionOpening';
import { openTask, resetTaskOpenings } from '@/components/features/agents/taskOpening';
import { UI_DURATION_ENTER_MS, UI_EASE } from '@/lib/motion';
import { PAGE_ENTRANCE, usePageEntrance, usePageIdentity } from './pageEntrance';

/** The route below the layout, as the router's tree has it. */
let segments: string[] = [];
/** Where the page has moved its own address to, while the route stayed. */
let address: string | undefined;

vi.mock('next/navigation', () => ({
  useSelectedLayoutSegments: () => segments,
  usePathname: () => address ?? `/${segments.join('/')}`,
}));

type FakeAnimation = {
  element: Element;
  keyframes: Keyframe[];
  options: KeyframeAnimationOptions;
  startTime: number | null;
  state: 'running' | 'cancelled' | 'finished';
  api: Animation;
};

let animations: FakeAnimation[] = [];
let reducedMotion = false;

function fakeAnimation(element: Element, keyframes: Keyframe[], options: KeyframeAnimationOptions) {
  let settle!: (ended: boolean) => void;
  const finished = new Promise<void>((resolve, reject) => {
    settle = (ended) => (ended ? resolve() : reject(new DOMException('Cancelled', 'AbortError')));
  });
  finished.catch(() => undefined);
  const animation: FakeAnimation = {
    element,
    keyframes,
    options,
    startTime: null,
    state: 'running',
    api: {
      get startTime() {
        return animation.startTime;
      },
      set startTime(time: number | null) {
        animation.startTime = time;
      },
      finished,
      cancel: () => {
        animation.state = 'cancelled';
        settle(false);
      },
      finish: () => {
        animation.state = 'finished';
        settle(true);
      },
    } as unknown as Animation,
  };
  return animation;
}

beforeEach(() => {
  segments = [];
  address = undefined;
  animations = [];
  reducedMotion = false;
  resetTaskOpenings();
  Object.defineProperty(Element.prototype, 'animate', {
    configurable: true,
    value(this: Element, keyframes: Keyframe[], options: KeyframeAnimationOptions) {
      const animation = fakeAnimation(this, keyframes, options);
      animations.push(animation);
      return animation.api;
    },
  });
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({ matches: reducedMotion && query.includes('reduce') })),
  );
});

afterEach(() => {
  cleanup();
  delete (Element.prototype as unknown as { animate?: unknown }).animate;
  vi.unstubAllGlobals();
});

/** Let a MutationObserver hear what the last render changed. */
const settled = () => act(async () => undefined);

function Identity() {
  return <output>{usePageIdentity()}</output>;
}

const identity = () => document.querySelector('output')!.textContent;

/**
 * The workspace in small: the page's elements inside it, drawn anew for each
 * `page`, and a dialog over it when `dialog` is set.
 */
function Workspace({ page, dialog = false }: { page: string; dialog?: boolean }) {
  const workspace = usePageEntrance<HTMLElement>();
  return (
    <main ref={workspace}>
      <header key={`header ${page}`}>{page}</header>
      <section key={`section ${page}`}>
        {page}
        {dialog ? <div role="dialog" aria-modal="true" /> : null}
      </section>
    </main>
  );
}

const elementsOf = (list: FakeAnimation[]) => list.map((animation) => animation.element.tagName);

describe('usePageIdentity', () => {
  it('names the section below the layout, each page of the settings, and on a task page the task', () => {
    const view = render(<Identity />);
    expect(identity()).toBe('');

    segments = ['settings', 'models'];
    view.rerender(<Identity />);
    expect(identity()).toBe('settings/models');

    segments = ['settings', 'account'];
    view.rerender(<Identity />);
    expect(identity()).toBe('settings/account');

    segments = ['admin'];
    view.rerender(<Identity />);
    expect(identity()).toBe('admin');

    segments = ['admin', 'users', 'acct_1'];
    view.rerender(<Identity />);
    expect(identity()).toBe('admin');

    segments = ['archived'];
    view.rerender(<Identity />);
    expect(identity()).toBe('archived');

    segments = ['ajob_1'];
    view.rerender(<Identity />);
    expect(identity()).toBe('task:ajob_1');
  });

  it('moves to a task opened from a task page at the click, and not again when its route arrives', () => {
    segments = ['ajob_1'];
    const view = render(<Identity />);

    act(() => openTask({ jobId: 'ajob_2', title: 'Other' }));
    expect(identity()).toBe('task:ajob_2');

    segments = ['ajob_2'];
    view.rerender(<Identity />);
    expect(identity()).toBe('task:ajob_2');
  });

  it('moves to a section at the click, and not again when its route arrives', () => {
    const stop = provideSectionNavigation(() => undefined);
    segments = ['ajob_1'];
    const view = render(<Identity />);

    act(() => void openSection('/settings/models'));
    expect(identity()).toBe('settings/models');

    segments = ['settings', 'models'];
    view.rerender(<Identity />);
    expect(identity()).toBe('settings/models');
    act(settleSectionOpening);
    expect(identity()).toBe('settings/models');

    act(() => void openSection('/admin/users'));
    expect(identity()).toBe('admin');
    act(settleSectionOpening);
    expect(identity()).toBe('settings/models');
    act(stop);
  });

  it('moves to a task drawn in a section’s place once, also from a page that is no task', () => {
    const stop = provideSectionNavigation(() => undefined);
    const view = render(<Identity />);
    act(() => void openSection('/archived'));
    expect(identity()).toBe('archived');

    act(() => {
      openTask({ jobId: 'ajob_2', title: 'Other' });
      settleSectionOpening('ajob_2');
    });
    expect(identity()).toBe('task:ajob_2');
    segments = ['ajob_2'];
    view.rerender(<Identity />);
    act(() => settleSectionOpening());
    expect(identity()).toBe('task:ajob_2');
    act(stop);
  });

  it('follows the address the task page moves by itself, but not to the next turn', () => {
    segments = ['ajob_1'];
    const view = render(<Identity />);
    window.history.replaceState(null, '', '/ajob_1');
    showTurn('ajob_1b', 'ajob_1');
    address = '/ajob_1b';
    view.rerender(<Identity />);
    expect(identity()).toBe('task:ajob_1');

    act(() => openTask({ jobId: 'ajob_2', title: 'Other' }));
    expect(identity()).toBe('task:ajob_2');
    address = '/ajob_2';
    view.rerender(<Identity />);
    expect(identity()).toBe('task:ajob_2');

    // Back to the first task, which its page shows at once: the page changes with the address.
    act(() => openTask({ jobId: 'ajob_1b', title: 'First', shown: true }));
    expect(identity()).toBe('task:ajob_2');
    address = '/ajob_1b';
    view.rerender(<Identity />);
    expect(identity()).toBe('task:ajob_1');
  });

  it('leaves a page that draws no opening as it is until the route arrives', () => {
    const view = render(<Identity />);

    // Run on the new-task page: the composer stays until the task's route arrives.
    act(() => openTask({ jobId: 'ajob_3', title: 'Created', prompt: 'Do it' }));
    expect(identity()).toBe('');

    segments = ['ajob_3'];
    view.rerender(<Identity />);
    expect(identity()).toBe('task:ajob_3');
  });

  it('ignores an opening that began before the route, for another task', () => {
    segments = ['admin', 'users'];
    const view = render(<Identity />);
    // Left behind: the reader moved elsewhere before its route arrived.
    act(() => openTask({ jobId: 'ajob_4', title: 'Left' }));

    segments = ['ajob_5'];
    view.rerender(<Identity />);
    expect(identity()).toBe('task:ajob_5');
  });
});

describe('usePageEntrance', () => {
  it('fades each new page in, and not the one the app opened on', () => {
    const view = render(<Workspace page="first" />);
    expect(animations).toEqual([]);

    segments = ['settings'];
    view.rerender(<Workspace page="settings" />);

    expect(elementsOf(animations)).toEqual(['HEADER', 'SECTION']);
    for (const animation of animations) {
      expect(animation.keyframes).toBe(PAGE_ENTRANCE);
      // It leaves no style behind once it ends.
      expect(animation.options).toEqual({
        duration: UI_DURATION_ENTER_MS,
        easing: UI_EASE,
        fill: 'none',
      });
    }
    // Drawn at once: the first frame is already half opaque, never blank. It
    // starts above where it rests, so it never reaches past the workspace's end.
    expect(PAGE_ENTRANCE[0]).toEqual({ opacity: 0.5, transform: 'translateY(-4px)' });
    expect(PAGE_ENTRANCE.at(-1)).toEqual({ opacity: 1, transform: 'none' });
  });

  it('fades each settings page in, and a second click goes straight to the newest', () => {
    segments = ['settings', 'models'];
    const view = render(<Workspace page="models" />);
    segments = ['settings', 'account'];
    view.rerender(<Workspace page="account" />);
    expect(elementsOf(animations)).toEqual(['HEADER', 'SECTION']);

    segments = ['settings', 'memory'];
    view.rerender(<Workspace page="memory" />);
    expect(animations.map((animation) => animation.state)).toEqual([
      'cancelled',
      'cancelled',
      'running',
      'running',
    ]);
  });

  it('keeps Admin still while the reader moves between its sections', () => {
    segments = ['settings', 'models'];
    const view = render(<Workspace page="models" />);
    segments = ['admin', 'users'];
    view.rerender(<Workspace page="users" />);
    expect(elementsOf(animations)).toEqual(['HEADER', 'SECTION']);

    segments = ['admin', 'hosts'];
    view.rerender(<Workspace page="hosts" />);
    segments = ['admin', 'users', 'acct_1'];
    view.rerender(<Workspace page="person" />);
    expect(animations).toHaveLength(2);
  });

  it('starts again from the next page, and leaves a page that stays alone', () => {
    const view = render(<Workspace page="first" />);
    segments = ['settings'];
    view.rerender(<Workspace page="settings" />);
    expect(animations).toHaveLength(2);

    segments = ['archived'];
    view.rerender(<Workspace page="archived" />);
    expect(animations.slice(0, 2).map((animation) => animation.state)).toEqual([
      'cancelled',
      'cancelled',
    ]);
    expect(animations).toHaveLength(4);
  });

  it('carries the entrance over to a page that takes the place of the moving one', async () => {
    segments = ['ajob_1'];
    const view = render(<Workspace page="first" />);
    view.rerender(<Workspace page="outline" />);
    act(() => openTask({ jobId: 'ajob_2', title: 'Other' }));
    expect(animations).toHaveLength(2);

    // The route answers within the entrance: the page replaces the outline
    // and joins the entrance where it is, not at full opacity.
    animations[0].startTime = 1000;
    segments = ['ajob_2'];
    view.rerender(<Workspace page="conversation" />);
    await settled();
    expect(elementsOf(animations.slice(2))).toEqual(['HEADER', 'SECTION']);
    for (const animation of animations.slice(2)) {
      expect(animation.keyframes).toBe(PAGE_ENTRANCE);
      expect(animation.startTime).toBe(1000);
    }

    // Once the entrance has ended, a page that comes in arrives as it is.
    act(() => animations[0].api.finish());
    await settled();
    view.rerender(<Workspace page="later" />);
    await settled();
    expect(animations).toHaveLength(4);
  });

  it('starts a page that arrives before the entrance’s first frame along with it', async () => {
    const view = render(<Workspace page="first" />);
    segments = ['settings'];
    view.rerender(<Workspace page="loading" />);
    view.rerender(<Workspace page="settings" />);
    await settled();
    expect(animations).toHaveLength(4);
    expect(animations.every((animation) => animation.startTime === null)).toBe(true);
  });

  it('ends the entrance at once when a dialog opens over the page', async () => {
    const view = render(<Workspace page="first" />);
    segments = ['settings'];
    view.rerender(<Workspace page="settings" />);
    view.rerender(<Workspace page="settings" dialog />);
    await settled();
    expect(animations.map((animation) => animation.state)).toEqual(['finished', 'finished']);

    // A page that arrives with its dialog open does not move.
    segments = ['archived'];
    view.rerender(<Workspace page="archived" dialog />);
    expect(animations).toHaveLength(2);
  });

  it('changes pages at once for a reader who asked for reduced motion', () => {
    reducedMotion = true;
    const view = render(<Workspace page="first" />);
    segments = ['settings'];
    view.rerender(<Workspace page="settings" />);
    expect(animations).toEqual([]);
  });
});
