// @vitest-environment jsdom

import { act, cleanup, render } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { UI_DURATION_ENTER_MS, UI_DURATION_FAST_MS, UI_STAGGER_MS } from '@/lib/motion';
import { useLateContent, useLateLine, useLateSections } from './lateContent';

/** What was faded in, in order, with its delay and duration. */
let faded: { id: string; delay: number; duration: number }[] = [];
let reduced = false;
const animate = HTMLElement.prototype.animate;

beforeEach(() => {
  faded = [];
  reduced = false;
  vi.stubGlobal('matchMedia', () => ({ matches: reduced }));
  HTMLElement.prototype.animate = function (this: HTMLElement, _: unknown, options: unknown) {
    const { delay = 0, duration } = options as { delay?: number; duration: number };
    faded.push({ id: this.id, delay, duration });
    return {} as Animation;
  } as unknown as HTMLElement['animate'];
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  HTMLElement.prototype.animate = animate;
});

function Part({ id, ready }: { id: string; ready: boolean }) {
  const late = useLateContent<HTMLDivElement>(ready);
  return ready ? <div ref={late} id={id} /> : <p>Loading</p>;
}

const Parts = ({ ready }: { ready: Record<string, boolean> }) => (
  <>
    {Object.entries(ready).map(([id, is]) => (
      <Part key={id} id={id} ready={is} />
    ))}
  </>
);

async function draw(element: ReactElement) {
  let view!: ReturnType<typeof render>;
  await act(async () => {
    view = render(element);
  });
  return async (next: ReactElement) => {
    await act(async () => view.rerender(next));
  };
}

describe('content that is read after the view is drawn', () => {
  it('fades in once, the parts of one update just after another', async () => {
    const redraw = await draw(<Parts ready={{ a: false, b: false, c: true }} />);
    expect(faded).toEqual([]);

    await redraw(<Parts ready={{ a: true, b: true, c: true }} />);
    expect(faded).toEqual([
      { id: 'a', delay: 0, duration: UI_DURATION_ENTER_MS },
      { id: 'b', delay: UI_STAGGER_MS, duration: UI_DURATION_ENTER_MS },
    ]);

    // Read again: neither the loading line nor the new numbers bring it back.
    await redraw(<Parts ready={{ a: false, b: true, c: true }} />);
    await redraw(<Parts ready={{ a: true, b: true, c: true }} />);
    expect(faded).toHaveLength(2);
  });

  it('fades quickly and together with reduced motion', async () => {
    reduced = true;
    const redraw = await draw(<Parts ready={{ a: false, b: false }} />);
    await redraw(<Parts ready={{ a: true, b: true }} />);
    expect(faded).toEqual([
      { id: 'a', delay: 0, duration: UI_DURATION_FAST_MS },
      { id: 'b', delay: 0, duration: UI_DURATION_FAST_MS },
    ]);
  });

  it('brings in a line that is empty until it is read', async () => {
    function Line({ words }: { words: string | null }) {
      return (
        <div ref={useLateLine<HTMLDivElement>()} id="line">
          {words === null ? null : <p>{words}</p>}
        </div>
      );
    }
    await draw(<Line words="there" />);
    expect(faded).toEqual([]);
    const redraw = await draw(<Line words={null} />);
    await redraw(<Line words="read" />);
    await redraw(<Line words="read again" />);
    expect(faded).toEqual([{ id: 'line', delay: 0, duration: UI_DURATION_ENTER_MS }]);
  });

  it('brings in the sections of a view that was loading, and not those it opens on', async () => {
    function View({ ready }: { ready: boolean }) {
      const root = useLateSections<HTMLDivElement>(ready);
      if (!ready) return <p>Loading</p>;
      return (
        <div ref={root}>
          <section data-context-section="" id="one" />
          <section data-context-section="" id="two" />
        </div>
      );
    }
    await draw(<View ready />);
    expect(faded).toEqual([]);

    const redraw = await draw(<View ready={false} />);
    await redraw(<View ready />);
    expect(faded.map(({ id }) => id)).toEqual(['one', 'two']);
  });
});
