// @vitest-environment jsdom
import { render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { correctPlace, ExitGhost, inertCopy, leaveGhost, placeCopy } from '@/lib/exitGhost';
import { UI_DURATION_EXIT_MS, UI_EASE } from '@/lib/motion';

/** A browser that runs Web Animations and whose reader wants motion, or not. */
function browser({ reduced = false } = {}) {
  let finish: () => void = () => {};
  const animate = vi.fn(() => ({
    finished: new Promise<void>((resolve) => {
      finish = resolve;
    }),
  }));
  Element.prototype.animate = animate as unknown as Element['animate'];
  window.matchMedia = vi.fn(() => ({ matches: reduced })) as unknown as typeof window.matchMedia;
  return { animate, finish: () => finish() };
}

const settle = () => new Promise<void>((resolve) => queueMicrotask(resolve));
const ghosts = () => [...document.querySelectorAll('[data-exit-ghost]')];

function Menu({ open }: { open: boolean }) {
  if (!open) return null;
  return (
    <div id="menu" role="menu" aria-label="Actions" data-testid="menu" className="ui-pop">
      <button id="first" role="menuitem">
        Rename
      </button>
      <ExitGhost />
    </div>
  );
}

describe('inertCopy', () => {
  it('is no row, step, section or control that something could look up', () => {
    const row = document.createElement('div');
    row.innerHTML =
      '<button id="x" data-step-key="s" data-focus="x:edit" aria-controls="y">Step</button><i data-call-group="g"></i>';
    row.dataset.sectionKey = 'todo';
    const copy = inertCopy(row);
    expect(copy.outerHTML).not.toMatch(/data-(step|section)-key|data-call-group|data-focus|id="/);
    expect(copy.textContent).toBe('Step');
    expect(row.querySelector('[data-step-key]')).not.toBeNull();
  });
});

describe('correctPlace', () => {
  const drawnAt = (top: number, left: number) => {
    const copy = document.createElement('div');
    placeCopy(copy, 'fixed', { top: 100, left: 20, width: 300 });
    vi.spyOn(copy, 'getBoundingClientRect').mockReturnValue({ top, left } as DOMRect);
    return copy;
  };

  it('makes up for an ancestor the copy is placed against', () => {
    const copy = drawnAt(140, 15);
    correctPlace(copy, { top: 100, left: 20 });
    expect(copy.style).toMatchObject({ top: '60px', left: '25px', width: '300px' });
  });

  it('leaves a copy drawn where it should be, and keeps the priority of the place', () => {
    const still = drawnAt(100.01, 20);
    correctPlace(still, { top: 100, left: 20 });
    expect(still.style.top).toBe('100px');
    const held = drawnAt(140, 20);
    held.style.setProperty('top', '100px', 'important');
    correctPlace(held, { top: 100, left: 20 });
    expect(held.style.top).toBe('60px');
    expect(held.style.getPropertyPriority('top')).toBe('important');
  });
});

describe('ExitGhost', () => {
  const original = Element.prototype.animate;
  const originalMatchMedia = window.matchMedia;

  beforeEach(() => {
    document.body.innerHTML = '';
  });

  afterEach(() => {
    Element.prototype.animate = original;
    window.matchMedia = originalMatchMedia;
  });

  it('removes the surface at once and fades a copy that is not a control', async () => {
    const { animate, finish } = browser();
    const { rerender } = render(<Menu open />);
    rerender(<Menu open={false} />);
    // The menu itself is gone in the same update.
    expect(document.getElementById('menu')).toBeNull();
    await settle();

    const [ghost] = ghosts();
    expect(ghost).toBeDefined();
    expect(ghost.textContent).toContain('Rename');
    expect(ghost.hasAttribute('inert')).toBe(true);
    expect(ghost.getAttribute('aria-hidden')).toBe('true');
    expect(ghost.getAttribute('role')).toBeNull();
    expect(ghost.getAttribute('aria-label')).toBeNull();
    expect(ghost.getAttribute('data-testid')).toBeNull();
    expect(ghost.querySelector('[id], [role]')).toBeNull();
    expect((ghost as HTMLElement).style.animation).toBe('none');
    expect((ghost as HTMLElement).style.pointerEvents).toBe('none');

    const [frames, timing] = animate.mock.calls[0] as unknown as [
      Keyframe[],
      KeyframeEffectOptions,
    ];
    expect(frames[1].opacity).toBe(0);
    expect(timing).toMatchObject({ duration: UI_DURATION_EXIT_MS, easing: UI_EASE });

    finish();
    await settle();
    await settle();
    expect(ghosts()).toEqual([]);
  });

  it('fades a dialog without shrinking its scrim, and replays no entrance inside it', async () => {
    const { animate } = browser();
    const root = document.createElement('div');
    root.innerHTML =
      '<button class="ui-scrim"></button><div class="ui-dialog-panel"><p class="ui-enter">Sure?</p></div>';
    document.body.append(root);
    const parent = root.parentNode;
    root.remove();
    leaveGhost(root, { parent });
    await settle();

    const [ghost] = ghosts();
    for (const part of ghost.querySelectorAll<HTMLElement>(
      '.ui-scrim, .ui-dialog-panel, .ui-enter',
    )) {
      expect(part.style.animation).toBe('none');
    }
    // The root keeps its size; the panel is what gives way.
    const [rootFrames] = animate.mock.calls[0] as unknown as [Keyframe[]];
    expect(rootFrames[1]).toEqual({ opacity: 0, transform: rootFrames[0].transform });
    const [panelFrames] = animate.mock.calls[1] as unknown as [Keyframe[]];
    expect(panelFrames[1]).toEqual({ transform: 'scale(0.98)' });
    expect(animate.mock.contexts[1]).toBe(ghost.querySelector('.ui-dialog-panel'));
  });

  it('sends a drawer back over the edge it came from', async () => {
    const { animate } = browser();
    const root = document.createElement('div');
    root.innerHTML = '<div class="ui-dialog-panel ui-drawer-panel">Entry</div>';
    document.body.append(root);
    root.remove();
    leaveGhost(root, { parent: document.body });
    await settle();
    const [frames] = animate.mock.calls[1] as unknown as [Keyframe[]];
    expect(frames[1]).toEqual({ transform: 'translateX(24px)' });
  });

  it('draws no copy with reduced motion', async () => {
    browser({ reduced: true });
    const { rerender } = render(<Menu open />);
    rerender(<Menu open={false} />);
    await settle();
    expect(ghosts()).toEqual([]);
  });

  it('draws no copy where the browser has no Web Animations', async () => {
    const { rerender } = render(<Menu open />);
    rerender(<Menu open={false} />);
    await settle();
    expect(ghosts()).toEqual([]);
  });

  it('draws no copy of a surface that is still in the page', async () => {
    browser();
    const surface = document.createElement('div');
    document.body.append(surface);
    // A cleanup that ran with nothing removed, as a development build does.
    leaveGhost(surface);
    await settle();
    expect(ghosts()).toEqual([]);
  });

  it('copies a surface already out of the page into the parent it had', async () => {
    browser();
    const surface = document.createElement('div');
    surface.textContent = 'Models';
    document.body.append(surface);
    const parent = surface.parentNode;
    surface.remove();
    leaveGhost(surface, { parent, arrived: 0.5 });
    await settle();
    const [ghost] = ghosts();
    expect(ghost.parentNode).toBe(document.body);
    expect(ghost.textContent).toBe('Models');
  });

  it('never copies a copy', async () => {
    browser();
    const surface = document.createElement('div');
    surface.setAttribute('data-exit-ghost', '');
    document.body.append(surface);
    const parent = surface.parentNode;
    surface.remove();
    leaveGhost(surface, { parent });
    await settle();
    expect(document.body.children).toHaveLength(0);
  });
});
