// @vitest-environment jsdom

import '@testing-library/jest-dom/vitest';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { drawnNow, leaveItself } from './leaveItself';

// jsdom lays nothing out and runs no animations, so both are stood in for:
// what is checked is what the page is left with during an exit and after it.

const BOX = { left: 100, top: 20, right: 400, bottom: 220, width: 300, height: 200 };
let finish: () => void;
const cancel = vi.fn();

beforeEach(() => {
  document.body.innerHTML =
    '<div id="row"><aside id="pane" class="flex" style="--width: 3px;"><p id="held">Held</p></aside></div>';
  vi.spyOn(Element.prototype, 'getClientRects').mockReturnValue([BOX] as unknown as DOMRectList);
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue(BOX as DOMRect);
  Element.prototype.animate = vi.fn(
    () => ({ finished: new Promise<void>((done) => (finish = done)), cancel }) as never,
  );
  Element.prototype.getAnimations = () => [];
  Element.prototype.scrollTo = vi.fn() as never;
});

afterEach(() => {
  vi.restoreAllMocks();
  cancel.mockClear();
  for (const name of ['animate', 'getAnimations', 'scrollTo']) {
    delete (Element.prototype as unknown as Record<string, unknown>)[name];
  }
  document.body.innerHTML = '';
});

const pane = () => document.querySelector<HTMLElement>('aside')!;

describe('leaveItself', () => {
  it('draws a hidden element out of reach where it was, and leaves it as the page has it', async () => {
    const element = pane();
    const before = element.outerHTML;
    const seen = drawnNow(element)!;
    element.hidden = true;
    const ended = vi.fn();
    const leaving = leaveItself(seen, { position: 'fixed', shift: 24, onEnd: ended });

    expect(leaving.putBack).toBe(false);
    expect(element.hidden).toBe(true);
    expect(element).toHaveAttribute('inert');
    expect(element).toHaveAttribute('aria-hidden', 'true');
    expect(element.style.position).toBe('fixed');
    expect(element.style.width).toBe('300px');
    expect(element.style.getPropertyPriority('display')).toBe('important');

    finish();
    await vi.waitFor(() => expect(ended).toHaveBeenCalledOnce());
    element.hidden = false;
    expect(element.outerHTML).toBe(before);
  });

  it('gives an element back the size that it had of its own', () => {
    const element = pane();
    element.style.height = '668px';
    const seen = drawnNow(element)!;
    element.hidden = true;
    const leaving = leaveItself(seen, { position: 'fixed' });
    expect(element.style.height).toBe('200px');
    leaving.end();
    expect(element.style.height).toBe('668px');
    expect(element.style.getPropertyPriority('height')).toBe('');
    expect(element.style.position).toBe('');
  });

  it('puts a removed element back without its ids, and takes it out again', () => {
    const element = pane();
    const row = element.parentElement!;
    const seen = drawnNow(element, true)!;
    element.remove();
    const leaving = leaveItself(seen, { position: 'fixed' });

    expect(leaving.putBack).toBe(true);
    expect(element.parentElement).toBe(row);
    expect(document.querySelector('#pane, #held')).toBeNull();
    leaving.end();
    expect(row).toBeEmptyDOMElement();
    // Ended once, whatever its animation reports afterwards.
    finish();
    leaving.end();
    expect(cancel).toHaveBeenCalledOnce();
  });

  it('gives an emptied element what it held for the length of the exit', () => {
    const element = pane();
    const held = element.firstElementChild!;
    const seen = drawnNow(element, true)!;
    held.remove();
    element.hidden = true;
    const leaving = leaveItself(seen, { position: 'fixed' });

    expect(element).toHaveTextContent('Held');
    expect(element).toHaveAttribute('id', 'pane');
    leaving.end();
    expect(element).toBeEmptyDOMElement();
  });

  it('has nothing to draw for an element that was not shown', () => {
    vi.mocked(Element.prototype.getClientRects).mockReturnValue([] as unknown as DOMRectList);
    expect(drawnNow(pane())).toBeNull();
  });
});
