// @vitest-environment jsdom
//
// A reader who pulls the transcript past an end. Safari reports the stretch, and its springing
// back, as an offset outside the content; Chrome keeps the offset at the end. jsdom has no layout,
// so the heights come from a table here, as in `useConversationScroll.dom.test.tsx`.

import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { useConversationScroll } from './useConversationScroll';

const VIEW = 600;
let content: number;
let observers: (() => void)[];

function Transcript() {
  const scroll = useConversationScroll({ turnKeys: ['t1', 't2'], conversationKey: 'one' });
  return (
    <div>
      <div ref={scroll.containerRef} data-testid="container">
        <div>
          <section data-turn-key="t1" />
          <section data-turn-key="t2" data-testid="newest" />
        </div>
        <div ref={scroll.composerRef} />
      </div>
      <output data-testid="mode">{scroll.mode}</output>
      <output data-testid="away">{String(scroll.awayFromBottom)}</output>
      <button type="button" onClick={() => scroll.jumpToTurn('t1')}>
        first
      </button>
    </div>
  );
}

const end = () => content - VIEW;
const frames = () => act(async () => void (await new Promise((done) => setTimeout(done, 50))));

/** Output joins the newest turn: the task that adds it, the observer, then a frame. */
async function output(height: number) {
  content += height;
  await act(async () => void screen.getByTestId('newest').append('more'));
  act(() => observers.forEach((report) => report()));
  await frames();
}

async function pullTo(region: HTMLElement, top: number) {
  fireEvent.wheel(region);
  region.scrollTop = top;
  fireEvent.scroll(region);
  await frames();
}

beforeEach(async () => {
  content = 2000;
  observers = [];
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(report: () => void) {
        observers.push(report);
      }
      observe() {}
      disconnect() {}
    },
  );
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(() => content);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(VIEW);
  render(<Transcript />);
  await frames();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('still follows the live end, which springs back by itself', async () => {
  const region = screen.getByTestId('container');
  expect(region.scrollTop).toBe(end());
  await pullTo(region, end() + 60);
  expect(screen.getByTestId('mode')).toHaveTextContent('following');
  expect(screen.getByTestId('away')).toHaveTextContent('false');

  // Less output than the stretch: the offset is left to spring back.
  await output(20);
  expect(region.scrollTop).toBe(end() + 40);

  // More of it: the end has passed the stretch, and is followed.
  await output(100);
  expect(region.scrollTop).toBe(end());
  expect(screen.getByTestId('mode')).toHaveTextContent('following');
});

it('is not put back at the top by output further down', async () => {
  const region = screen.getByTestId('container');
  fireEvent.click(screen.getByRole('button', { name: 'first' }));
  await frames();
  await pullTo(region, -48);
  await output(120);
  expect(region.scrollTop).toBe(-48);
  expect(screen.getByTestId('mode')).toHaveTextContent('reading');
});
