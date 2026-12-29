// @vitest-environment jsdom
import { fireEvent } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createRoom, riseFor } from './roomUnderBox';

vi.mock('@/lib/motion', async (original) => ({
  ...(await original<typeof import('@/lib/motion')>()),
  motionAllowed: () => false,
}));

// A 404x685 phone: the box is 240px from the top of the pane, its controls 390px, and 170px are
// free under it.
const PHONE = { free: 170, boxOver: 240, rowOver: 390, risen: 0 };

describe('riseFor', () => {
  it('leaves the box where it is when the popup has the least it needs', () => {
    expect(riseFor({ ...PHONE, wanted: 400, least: 160 })).toBe(0);
    // A shorter popup that fits whole.
    expect(riseFor({ ...PHONE, wanted: 120, least: 302 })).toBe(0);
  });

  it('shows the popup whole once it has to rise', () => {
    expect(riseFor({ ...PHONE, wanted: 330, least: 302 })).toBe(160);
  });

  it('stops with the box at the top of the pane, and the popup scrolls', () => {
    expect(riseFor({ ...PHONE, wanted: 480, least: 302 })).toBe(240);
  });

  it('goes on in a shorter window until the popup has its least', () => {
    expect(riseFor({ ...PHONE, free: 10, wanted: 480, least: 302 })).toBe(292);
  });

  it('never takes the row of controls out of view', () => {
    expect(riseFor({ ...PHONE, free: -200, wanted: 480, least: 302 })).toBe(390);
  });

  it('rises further for a popup that grew, and does not go back for one that shrank', () => {
    expect(riseFor({ ...PHONE, wanted: 400, least: 302, risen: 160 })).toBe(230);
    expect(riseFor({ ...PHONE, wanted: 80, least: 302, risen: 160 })).toBe(160);
  });

  it('does not lower a box the reader has scrolled past the top', () => {
    expect(
      riseFor({ free: 400, boxOver: -60, rowOver: 90, risen: 0, wanted: 480, least: 420 }),
    ).toBe(20);
  });
});

describe('the room under the box', () => {
  /** The pane, and the bottom of what is on screen. */
  let pane = { height: 560, width: 404 };
  let stop = () => {};

  beforeEach(() => {
    vi.useFakeTimers();
    pane = { height: 560, width: 404 };
  });
  afterEach(() => {
    stop();
    vi.useRealTimers();
  });

  /** A box 200px down the pane and 150px tall, its controls 100px into it. */
  function page() {
    const paneElement = document.createElement('div');
    paneElement.innerHTML = '<div><section class="ui-new-task-column"></section></div>';
    const column = paneElement.querySelector('section')!;
    Object.defineProperty(paneElement, 'clientWidth', { get: () => pane.width });
    const at = (top: number, height: number) => {
      const element = column.appendChild(document.createElement('div'));
      element.getBoundingClientRect = () =>
        new DOMRect(0, top + (Number.parseFloat(column.style.top) || 0), 300, height);
      return element;
    };
    const box = at(200, 150);
    const trigger = at(300, 36);
    const { room, watch } = createRoom();
    stop = watch();
    const popup = (wanted: number) => {
      const element = document.createElement('div');
      const ask = () =>
        room.raise({
          popup: element,
          box,
          trigger,
          wanted,
          least: 160,
          bottom: pane.height - 16,
          moved,
        });
      const moved = vi.fn(() => void ask());
      return {
        ask,
        moved,
        close: () => room.release(element),
        /** More comes into the popup, and is on the page before anything is drawn. */
        hold: async (height: number) => {
          wanted = height;
          element.append(document.createElement('div'));
          await Promise.resolve();
        },
      };
    };
    return { popup, risen: () => Math.abs(Number.parseFloat(column.style.top) || 0) };
  }

  it('goes back once the popup has faded, not before', () => {
    const { popup, risen } = page();
    const menu = popup(300);
    pane.height = 480;
    menu.ask();
    expect(risen()).toBe(186);
    menu.close();
    vi.advanceTimersByTime(100);
    expect(risen()).toBe(186);
    vi.advanceTimersByTime(200);
    expect(risen()).toBe(0);
  });

  it('rises for the larger of two that are open, and goes back to what the other needs', () => {
    const { popup, risen } = page();
    pane.height = 480;
    const list = popup(170);
    const settings = popup(300);
    list.ask();
    expect(risen()).toBe(56);
    settings.ask();
    expect(risen()).toBe(186);
    // The list asks again as anything scrolls. The box stays.
    list.ask();
    expect(risen()).toBe(186);

    list.moved.mockClear();
    settings.close();
    // Also while the other fades.
    list.ask();
    expect(risen()).toBe(186);
    vi.advanceTimersByTime(300);
    expect(risen()).toBe(56);
    expect(list.moved).toHaveBeenCalled();
    list.close();
    vi.advanceTimersByTime(300);
    expect(risen()).toBe(0);
  });

  it('works the rise out anew when the window changes under an open popup', () => {
    const { popup, risen } = page();
    pane.height = 480;
    const menu = popup(300);
    menu.ask();
    expect(risen()).toBe(186);
    pane = { height: 800, width: 844 };
    menu.ask();
    expect(risen()).toBe(0);
  });

  it('rises on for what comes into an open popup, and not for one that has closed', async () => {
    const { popup, risen } = page();
    pane.height = 480;
    const settings = popup(140);
    settings.ask();
    expect(risen()).toBe(26);
    await settings.hold(184);
    expect(risen()).toBe(70);
    settings.close();
    settings.moved.mockClear();
    await settings.hold(300);
    expect(settings.moved).not.toHaveBeenCalled();
  });

  it('rises for what comes into a popup under a press once the press is over', async () => {
    const { popup, risen } = page();
    pane.height = 480;
    const list = popup(140);
    list.ask();
    fireEvent.pointerDown(document.body);
    await list.hold(184);
    vi.advanceTimersByTime(1000);
    expect(risen()).toBe(26);
    fireEvent.pointerUp(document.body);
    // Its click may still come.
    list.ask();
    expect(risen()).toBe(26);
    vi.advanceTimersByTime(100);
    expect(risen()).toBe(70);

    // Not for more that has gone again, nor for a popup that the press closes.
    fireEvent.pointerDown(document.body);
    await list.hold(220);
    await list.hold(160);
    fireEvent.pointerUp(document.body);
    vi.advanceTimersByTime(100);
    expect(risen()).toBe(70);
    fireEvent.pointerDown(document.body);
    await list.hold(220);
    fireEvent.pointerUp(document.body);
    list.close();
    vi.advanceTimersByTime(300);
    expect(risen()).toBe(0);
  });

  it('rises under a press for a popup that opens, and in a window that turns', () => {
    const { popup, risen } = page();
    pane.height = 480;
    fireEvent.pointerDown(document.body);
    const menu = popup(140);
    menu.ask();
    expect(risen()).toBe(26);
    pane = { height: 460, width: 844 };
    menu.ask();
    expect(risen()).toBe(46);
  });

  it('stays under a press until its click, and does not wait for one that a menu took', () => {
    const { popup, risen } = page();
    pane.height = 480;
    const menu = popup(300);
    menu.ask();
    fireEvent.pointerDown(document.body);
    menu.close();
    vi.advanceTimersByTime(1000);
    expect(risen()).toBe(186);
    fireEvent.pointerUp(document.body);
    vi.advanceTimersByTime(100);
    expect(risen()).toBe(0);

    menu.ask();
    fireEvent.pointerDown(document.body, { button: 2 });
    fireEvent.contextMenu(document.body);
    menu.close();
    vi.advanceTimersByTime(300);
    expect(risen()).toBe(0);
  });
});
