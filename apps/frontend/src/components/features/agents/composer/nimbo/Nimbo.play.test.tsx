// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, createEvent, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { Nimbo } from './Nimbo';
import { DIZZY_MS, DOUBLE_POKE_MS, PLAYED, TICKLE_AFTER_MS, TICKLE_MOST_MS } from './play';
import { POKES_TO_RAIN } from './useNimbo';

const onPlay = vi.fn();
const nimbo = () => screen.getByRole('button', { name: 'Play with Nimbo' });
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));
/**
 * Each poke and pick-up it told its page of, and each play it told the document of, in order. A
 * poke it tells both of is listed once.
 */
let seen: string[] = [];
const played = () => seen;
const heard = (event: Event) => {
  const how = (event as CustomEvent<string>).detail;
  if (how !== 'poke') seen.push(how);
};

/** A movement it was set on, with its keyframes, as a browser would run them. */
interface Movement {
  on: Element;
  frames: Keyframe[];
  cancel: ReturnType<typeof vi.fn>;
  onfinish: (() => void) | null;
}
let movements: Movement[] = [];
const turnsAbout = (movement: Movement) =>
  movement.frames.some(({ transform }) => String(transform).includes('rotate(360deg)'));

/** A browser that animates, or one whose reader asked for less motion. */
function browser(moves: boolean) {
  vi.stubGlobal('matchMedia', () => ({ matches: !moves }));
  HTMLElement.prototype.animate = function animate(this: HTMLElement, frames: Keyframe[]) {
    const movement: Movement = { on: this, frames, cancel: vi.fn(), onfinish: null };
    movements.push(movement);
    return movement as unknown as Animation;
  } as unknown as HTMLElement['animate'];
}

/** Nimbo on the page, with the rest of its play loaded. */
async function seated(cheering = false) {
  const view = render(
    <LocaleProvider>
      <Nimbo cheering={cheering} onPlay={onPlay} />
    </LocaleProvider>,
  );
  return view;
}

const mouse = (clientX: number, clientY: number, pointerType = 'mouse') => ({
  pointerId: 1,
  button: 0,
  clientX,
  clientY,
  pointerType,
});

/** Picks it up and carries it through `places`, one every `ms`. */
function carry(places: [number, number][], ms: number) {
  fireEvent.pointerDown(nimbo(), mouse(0, 0));
  for (const [x, y] of places) {
    pass(ms);
    fireEvent.pointerMove(nimbo(), mouse(x, y));
  }
}
const letGo = (x: number, y: number) => fireEvent.pointerUp(nimbo(), mouse(x, y));

/** A straight way to the right, where it has the most room, at `speed` px/ms. */
const rightwards = (speed: number): [number, number][] =>
  Array.from({ length: 8 }, (_, step) => [(step + 1) * 16 * speed, 0]);
/** To and fro, `turns` times. */
const toAndFro = (turns: number): [number, number][] =>
  Array.from({ length: turns + 1 }, (_, turn) => [turn % 2 ? 0 : -80, 0]);

beforeEach(() => {
  vi.useFakeTimers();
  movements = [];
  seen = [];
  onPlay.mockReset();
  onPlay.mockImplementation((how: string) => seen.push(how));
  document.addEventListener(PLAYED, heard);
  browser(true);
  // Its seat, with room on every side.
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
    new DOMRect(300, 300, 74, 64),
  );
});
afterEach(() => {
  document.removeEventListener(PLAYED, heard);
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  delete (HTMLElement.prototype as Partial<HTMLElement>).animate;
});

describe('a fling', () => {
  /** How far to the right of its seat it is drawn. */
  const along = () => Number(/translate\((-?[\d.]+)px/.exec(nimbo().style.transform)?.[1]);

  it('flies amazed when let go fast, and lands glad', async () => {
    await seated();
    carry(rightwards(2), 16);
    letGo(256, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'amazed');
    expect(nimbo()).toHaveAttribute('data-flying');
    // The round eyes of its amazement, not the calm ones.
    expect(nimbo().querySelectorAll('.ui-nimbo-eyes circle[r="6.6"]')).toHaveLength(2);
    expect(along()).toBe(256);
    // It goes on the way it was thrown.
    pass(100);
    const soon = along();
    expect(soon).toBeGreaterThan(256 + 100);
    pass(50);
    expect(along()).toBeGreaterThan(soon);
    expect(played()).not.toContain('fling');
    // The squash and the lean are the figure's, not the button's.
    expect((nimbo().firstElementChild as HTMLElement).style.transform).toMatch(/^rotate\(.+scale/);
    pass(1_500);
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
    expect(played()).toContain('fling');
    // The flight gives way to the drift back to its seat, from where it ended.
    expect(nimbo()).not.toHaveAttribute('data-flying');
    expect(nimbo().style.transform).toBe('');
    expect((nimbo().firstElementChild as HTMLElement).style.transform).toBe('');
    const back = movements[movements.length - 1]!;
    expect(back.on).toBe(nimbo());
    expect(back.frames[1]).toEqual({ transform: 'none' });
    expect(String(back.frames[0]!.transform)).toMatch(/^translate\(/);
    pass(2_000);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
  });

  it('never leaves its room, whichever way it is thrown', async () => {
    await seated();
    // The window is 1024 wide and its seat is at 300, 74 wide.
    carry(rightwards(3), 16);
    letGo(384, 0);
    for (let frame = 0; frame < 110; frame += 1) {
      pass(16);
      if (!nimbo().hasAttribute('data-flying')) break;
      expect(along()).toBeLessThanOrEqual(1024 - 374);
      expect(along()).toBeGreaterThanOrEqual(-300);
    }
    expect(nimbo()).not.toHaveAttribute('data-flying');
  });

  it('does not fly when let go slowly', async () => {
    await seated();
    carry(rightwards(0.5), 16);
    letGo(64, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
    expect(nimbo()).not.toHaveAttribute('data-flying');
    expect(movements.filter(({ on }) => on === nimbo())).toHaveLength(1);
    expect(played()).toEqual(['held']);
  });

  it('does not fly when the hand stopped before it opened', async () => {
    await seated();
    carry(rightwards(2), 16);
    pass(150);
    letGo(256, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
  });

  it('goes straight back to its seat with reduced motion', async () => {
    browser(false);
    await seated();
    carry(rightwards(2), 16);
    letGo(256, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
    expect(nimbo().style.transform).toBe('');
    expect(movements).toHaveLength(0);
  });

  it('is caught in flight and stays in the hand', async () => {
    await seated();
    carry(rightwards(2), 16);
    letGo(256, 0);
    pass(100);
    // Where the flight has taken it by now.
    vi.mocked(HTMLElement.prototype.getBoundingClientRect).mockReturnValueOnce(
      new DOMRect(500, 300, 74, 64),
    );
    fireEvent.pointerDown(nimbo(), mouse(530, 320));
    expect(nimbo()).not.toHaveAttribute('data-flying');
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
    expect(nimbo().style.transform).toBe('translate(200px, 0px)');
    expect((nimbo().firstElementChild as HTMLElement).style.transform).toBe('');
    // The flight is over: it does not go on under the hand.
    pass(300);
    expect(nimbo().style.transform).toBe('translate(200px, 0px)');
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
    fireEvent.pointerMove(nimbo(), mouse(540, 320));
    expect(nimbo().style.transform).toBe('translate(210px, 0px)');
    pass(300);
    letGo(540, 320);
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
    expect(played()).not.toContain('fling');
  });

  it('cheers instead when a task starts while it is held', async () => {
    const { rerender } = await seated();
    carry(rightwards(2), 16);
    rerender(
      <LocaleProvider>
        <Nimbo cheering onPlay={onPlay} />
      </LocaleProvider>,
    );
    movements.length = 0;
    letGo(256, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'cheering');
    // It does not fly, and drifts back from where it was let go.
    expect(nimbo()).not.toHaveAttribute('data-flying');
    expect(movements.some(({ on }) => on === nimbo())).toBe(true);
  });
});

describe('a shake', () => {
  it('makes it dizzy in the hand, and for a while after', async () => {
    await seated();
    carry(toAndFro(7), 100);
    expect(nimbo()).toHaveAttribute('data-mood', 'dizzy');
    // Its eyes go round, and two stars circle its head.
    expect(nimbo().querySelectorAll('.ui-nimbo-coil')).toHaveLength(2);
    expect(nimbo().querySelectorAll('.ui-nimbo-orbit')).toHaveLength(2);
    pass(400);
    letGo(-80, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'dizzy');
    // A poke does nothing to it now, and neither does a finger that stays.
    fireEvent.click(nimbo());
    fireEvent.pointerDown(nimbo(), mouse(0, 0));
    pass(TICKLE_AFTER_MS + 100);
    fireEvent.pointerUp(nimbo(), mouse(0, 0));
    expect(nimbo()).toHaveAttribute('data-mood', 'dizzy');
    expect(nimbo()).not.toHaveAttribute('data-tickled');
    expect(played()).toEqual(['held']);
    const before = movements.length;
    pass(DIZZY_MS);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
    expect(nimbo().querySelector('.ui-nimbo-coil')).toBeNull();
    // It shakes its head once.
    expect(movements).toHaveLength(before + 1);
    expect(played()).toEqual(['held', 'dizzy']);
    fireEvent.click(nimbo());
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
  });

  it('is not a slow drag back and forth', async () => {
    await seated();
    carry(toAndFro(10), 400);
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
    pass(400);
    letGo(-80, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
  });

  it('does not fly when it is let go dizzy', async () => {
    await seated();
    carry([...toAndFro(7), ...rightwards(2)], 16);
    letGo(256, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'dizzy');
    expect(nimbo()).not.toHaveAttribute('data-flying');
  });

  it('shows on its face alone with reduced motion', async () => {
    browser(false);
    await seated();
    carry(toAndFro(7), 100);
    letGo(-80, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'dizzy');
    pass(DIZZY_MS);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
    expect(movements).toHaveLength(0);
  });
});

describe('a double-click', () => {
  it('is a spin in place of the second trick', async () => {
    await seated();
    fireEvent.click(nimbo());
    await act(async () => {});
    pass(DOUBLE_POKE_MS - 50);
    fireEvent.click(nimbo());
    await act(async () => {});
    expect(movements.map(turnsAbout)).toEqual([false, true]);
    expect(movements[1]!.frames[0]).toMatchObject({ transformOrigin: '50% 56%' });
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
  });

  it('is not two pokes further apart', async () => {
    await seated();
    fireEvent.click(nimbo());
    pass(DOUBLE_POKE_MS + 20);
    fireEvent.click(nimbo());
    await act(async () => {});
    expect(movements.map(turnsAbout)).toEqual([false, false]);
  });

  it('is given to a second Enter as well', async () => {
    await seated();
    fireEvent.click(nimbo(), { detail: 0 });
    pass(100);
    fireEvent.click(nimbo(), { detail: 0 });
    await act(async () => {});
    expect(movements.map(turnsAbout)).toEqual([false, true]);
  });

  it('counts towards the rain, and every other fast poke spins', async () => {
    await seated();
    for (let poke = 0; poke < POKES_TO_RAIN - 1; poke += 1) {
      fireEvent.click(nimbo());
      pass(60);
    }
    await act(async () => {});
    expect(movements.map(turnsAbout)).toEqual([false, true, false, true]);
    fireEvent.click(nimbo());
    expect(nimbo()).toHaveAttribute('data-mood', 'stormy');
    // It tells the document which pokes it answered with a spin.
    expect(played()).toEqual(['poke', 'poke', 'spin', 'poke', 'poke', 'spin', 'poke']);
  });
});

describe('a tickle', () => {
  const finger = (x: number, y: number) => mouse(x, y, 'touch');

  it('leaves a cheer that began under the finger', async () => {
    const { rerender } = await seated();
    fireEvent.pointerDown(nimbo(), finger(10, 10));
    pass(TICKLE_AFTER_MS + 10);
    rerender(
      <LocaleProvider>
        <Nimbo cheering onPlay={onPlay} />
      </LocaleProvider>,
    );
    expect(nimbo()).toHaveAttribute('data-mood', 'cheering');
    fireEvent.pointerUp(nimbo(), finger(10, 10));
    pass(3_000);
    expect(nimbo()).toHaveAttribute('data-mood', 'cheering');
  });

  it('comes of a finger that stays, for as long as it stays', async () => {
    await seated();
    fireEvent.pointerDown(nimbo(), finger(10, 10));
    pass(TICKLE_AFTER_MS - 50);
    expect(nimbo()).not.toHaveAttribute('data-tickled');
    // A finger never lies quite still.
    fireEvent.pointerMove(nimbo(), finger(12, 11));
    pass(60);
    expect(nimbo()).toHaveAttribute('data-tickled');
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
    expect(played()).toEqual(['tickle']);
    pass(2_000);
    expect(nimbo()).toHaveAttribute('data-tickled');
    fireEvent.pointerUp(nimbo(), finger(12, 11));
    expect(nimbo()).not.toHaveAttribute('data-tickled');
    // The click of that release is no poke.
    fireEvent.click(nimbo(), { detail: 1 });
    expect(played()).toEqual(['tickle']);
    pass(2_000);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
    fireEvent.click(nimbo(), { detail: 1 });
    expect(played()).toEqual(['tickle', 'poke']);
  });

  it('ends by itself after three seconds', async () => {
    await seated();
    fireEvent.pointerDown(nimbo(), finger(10, 10));
    pass(TICKLE_AFTER_MS + TICKLE_MOST_MS - 100);
    expect(nimbo()).toHaveAttribute('data-tickled');
    pass(200);
    expect(nimbo()).not.toHaveAttribute('data-tickled');
    pass(2_000);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
    fireEvent.pointerUp(nimbo(), finger(10, 10));
    fireEvent.click(nimbo(), { detail: 1 });
    expect(played()).toEqual(['tickle']);
  });

  it('is not a short press, which stays a poke', async () => {
    await seated();
    fireEvent.pointerDown(nimbo(), finger(10, 10));
    pass(300);
    fireEvent.pointerUp(nimbo(), finger(10, 10));
    fireEvent.click(nimbo(), { detail: 1 });
    pass(1_000);
    expect(nimbo()).not.toHaveAttribute('data-tickled');
    expect(played()).toEqual(['poke']);
  });

  it('is not a long press that moves, which is a drag', async () => {
    await seated();
    fireEvent.pointerDown(nimbo(), finger(10, 10));
    pass(200);
    fireEvent.pointerMove(nimbo(), finger(50, 10));
    pass(TICKLE_AFTER_MS + 500);
    expect(nimbo()).not.toHaveAttribute('data-tickled');
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
    expect(played()).toEqual(['held']);
  });

  it('turns into a drag when the finger moves off', async () => {
    await seated();
    fireEvent.pointerDown(nimbo(), finger(10, 10));
    pass(TICKLE_AFTER_MS + 100);
    fireEvent.pointerMove(nimbo(), finger(60, 10));
    expect(nimbo()).not.toHaveAttribute('data-tickled');
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
  });

  it('does not come in its rain', async () => {
    await seated();
    for (let poke = 0; poke < POKES_TO_RAIN; poke += 1) fireEvent.click(nimbo());
    fireEvent.pointerDown(nimbo(), finger(10, 10));
    pass(TICKLE_AFTER_MS + 100);
    expect(nimbo()).toHaveAttribute('data-mood', 'stormy');
    expect(nimbo()).not.toHaveAttribute('data-tickled');
  });

  it('keeps the system’s menu away from a finger, and leaves it to the mouse', async () => {
    await seated();
    const menu = () => {
      const event = createEvent.contextMenu(nimbo());
      fireEvent(nimbo(), event);
      return event.defaultPrevented;
    };
    expect(menu()).toBe(false);
    fireEvent.pointerDown(nimbo(), finger(10, 10));
    expect(menu()).toBe(true);
    fireEvent.pointerUp(nimbo(), finger(10, 10));
    fireEvent.pointerDown(nimbo(), mouse(10, 10));
    expect(menu()).toBe(false);
  });
});

describe('let go while there is something the reader has to see', () => {
  const held = (wakeful: boolean) =>
    render(
      <LocaleProvider>
        <Nimbo feels="sad" since={1} wakeful={wakeful} onPlay={onPlay} />
      </LocaleProvider>,
    );

  it('shows that at once, and not the glad face of its play', async () => {
    held(true);
    expect(nimbo()).toHaveAttribute('data-mood', 'sad');
    carry([[30, 0]], 400);
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
    pass(400);
    letGo(30, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'sad');
  });

  it('is glad first about anything less', async () => {
    held(false);
    carry([[30, 0]], 400);
    pass(400);
    letGo(30, 0);
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
    pass(1_800);
    expect(nimbo()).toHaveAttribute('data-mood', 'sad');
  });
});
