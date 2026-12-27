// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { Nimbo, type NimboLook } from './Nimbo';
// What it does under the pointer, which on the page comes with its reactions.
import './play';
import { POKES_TO_RAIN, SLEEPS_AFTER_MS } from './useNimbo';

const box = createRef<HTMLTextAreaElement>();

function page(cheering = false, look: NimboLook = {}) {
  return (
    <LocaleProvider>
      <textarea ref={box} aria-label="Task" />
      <Nimbo taskBox={box} cheering={cheering} {...look} />
    </LocaleProvider>
  );
}

const nimbo = () => screen.getByRole('button', { name: 'Play with Nimbo' });
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  // Its seat, with room on every side.
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
    new DOMRect(300, 300, 74, 64),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('Nimbo', () => {
  it('is glad of a poke, and calm again after it', () => {
    render(page());
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
    fireEvent.click(nimbo());
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
    pass(2_000);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
  });

  it('rains when poked too often, and a rainbow follows', () => {
    render(page());
    for (let poke = 0; poke < POKES_TO_RAIN; poke += 1) fireEvent.click(nimbo());
    expect(nimbo()).toHaveAttribute('data-mood', 'stormy');
    fireEvent.click(nimbo());
    expect(nimbo()).toHaveAttribute('data-mood', 'stormy');
    pass(2_500);
    expect(nimbo()).toHaveAttribute('data-mood', 'rainbow');
    pass(2_500);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
  });

  it('does not rain for pokes far apart', () => {
    render(page());
    for (let poke = 0; poke < POKES_TO_RAIN + 1; poke += 1) {
      fireEvent.click(nimbo());
      pass(1_000);
    }
    expect(nimbo()).not.toHaveAttribute('data-mood', 'stormy');
  });

  it('falls asleep when left alone, and wakes as the reader types', () => {
    render(page());
    pass(SLEEPS_AFTER_MS + 100);
    expect(nimbo()).toHaveAttribute('data-mood', 'asleep');
    fireEvent.input(box.current!, { target: { value: 'Fix' } });
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
  });

  it('shows how it feels about the page, and the reader’s play before that', () => {
    const { rerender } = render(page(false, { feels: 'confused' }));
    expect(nimbo()).toHaveAttribute('data-mood', 'confused');
    fireEvent.click(nimbo());
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
    pass(2_000);
    expect(nimbo()).toHaveAttribute('data-mood', 'confused');
    for (let poke = 0; poke < POKES_TO_RAIN; poke += 1) fireEvent.click(nimbo());
    expect(nimbo()).toHaveAttribute('data-mood', 'stormy');
    pass(2_500);
    expect(nimbo()).toHaveAttribute('data-mood', 'rainbow');
    pass(2_500);
    expect(nimbo()).toHaveAttribute('data-mood', 'confused');
    rerender(page(true, { feels: 'confused' }));
    expect(nimbo()).toHaveAttribute('data-mood', 'cheering');
    rerender(page(false, { feels: 'confused' }));
    fireEvent.pointerDown(nimbo(), { pointerId: 1, button: 0, clientX: 0, clientY: 0 });
    fireEvent.pointerMove(nimbo(), { pointerId: 1, button: 0, clientX: 40, clientY: -30 });
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
    fireEvent.pointerUp(nimbo(), { pointerId: 1, button: 0, clientX: 40, clientY: -30 });
    pass(2_000);
    expect(nimbo()).toHaveAttribute('data-mood', 'confused');
    rerender(page());
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
  });

  it('wears the face of what it feels, and in play keeps only what it has on', () => {
    const art = { face: <path id="face" />, front: <path id="hat" /> };
    render(page(false, { feels: 'sad', art }));
    expect(nimbo().querySelector('#face')).toBeInTheDocument();
    fireEvent.click(nimbo());
    expect(nimbo().querySelector('#face')).not.toBeInTheDocument();
    expect(nimbo().querySelector('#hat')).toBeInTheDocument();
  });

  it('falls asleep over what it feels, and a new feeling wakes it', () => {
    const { rerender } = render(page(false, { feels: 'amazed' }));
    pass(SLEEPS_AFTER_MS + 100);
    expect(nimbo()).toHaveAttribute('data-mood', 'asleep');
    rerender(page(false, { feels: 'confused' }));
    expect(nimbo()).toHaveAttribute('data-mood', 'confused');
    pass(SLEEPS_AFTER_MS + 100);
    expect(nimbo()).toHaveAttribute('data-mood', 'asleep');
  });

  it('is woken by a new reaction that feels the same as the last', () => {
    const { rerender } = render(page(false, { feels: 'amazed', since: 1 }));
    pass(SLEEPS_AFTER_MS + 100);
    expect(nimbo()).toHaveAttribute('data-mood', 'asleep');
    rerender(page(false, { feels: 'amazed', since: 2 }));
    expect(nimbo()).toHaveAttribute('data-mood', 'amazed');
  });

  it('stays awake for as long as what it feels keeps it up', () => {
    const { rerender } = render(page(false, { feels: 'busy', wakeful: true }));
    pass(3 * SLEEPS_AFTER_MS);
    expect(nimbo()).toHaveAttribute('data-mood', 'busy');
    rerender(page());
    pass(SLEEPS_AFTER_MS + 100);
    expect(nimbo()).toHaveAttribute('data-mood', 'asleep');
  });

  it('cheers while a task is being started', () => {
    const { rerender } = render(page());
    rerender(page(true));
    expect(nimbo()).toHaveAttribute('data-mood', 'cheering');
    rerender(page(false));
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
  });

  it('is picked up by a drag, and let go is not a poke', () => {
    render(page());
    const at = (clientX: number, clientY: number) => ({
      pointerId: 1,
      button: 0,
      clientX,
      clientY,
    });
    fireEvent.pointerDown(nimbo(), at(0, 0));
    fireEvent.pointerMove(nimbo(), at(40, -30));
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
    expect(nimbo().style.transform).toBe('translate(40px, -30px)');
    fireEvent.pointerUp(nimbo(), at(40, -30));
    expect(nimbo().style.transform).toBe('');
    fireEvent.click(nimbo(), { detail: 1 });
    pass(2_000);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
  });

  const touch = (pointerId: number, clientX: number, clientY: number) => ({
    pointerId,
    button: 0,
    clientX,
    clientY,
    pointerType: 'touch',
  });

  it('answers the next tap after a drag that ended in no click', () => {
    render(page());
    for (const end of [
      fireEvent.pointerUp,
      fireEvent.pointerCancel,
      fireEvent.lostPointerCapture,
    ]) {
      fireEvent.pointerDown(nimbo(), touch(1, 0, 0));
      fireEvent.pointerMove(nimbo(), touch(1, 40, -30));
      end(nimbo(), touch(1, 40, -30));
      pass(2_000);
      expect(nimbo()).toHaveAttribute('data-mood', 'calm');
      fireEvent.pointerDown(nimbo(), touch(2, 0, 0));
      fireEvent.pointerUp(nimbo(), touch(2, 0, 0));
      fireEvent.click(nimbo(), { detail: 1 });
      expect(nimbo()).toHaveAttribute('data-mood', 'happy');
      pass(2_000);
    }
  });

  it('stays with the first finger when a second one touches it', () => {
    render(page());
    fireEvent.pointerDown(nimbo(), touch(1, 0, 0));
    fireEvent.pointerMove(nimbo(), touch(1, 40, -30));
    fireEvent.pointerDown(nimbo(), touch(2, 5, 5));
    fireEvent.pointerUp(nimbo(), touch(2, 5, 5));
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
    fireEvent.pointerUp(nimbo(), touch(1, 40, -30));
    expect(nimbo().style.transform).toBe('');
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
  });

  it('stays inside the window', () => {
    render(page());
    fireEvent.pointerDown(nimbo(), touch(1, 0, 0));
    fireEvent.pointerMove(nimbo(), touch(1, -5_000, 5_000));
    expect(nimbo().style.transform).toBe(`translate(-300px, ${window.innerHeight - 364}px)`);
  });

  it('is still held when a cheer starts or ends, and cheers once it is let go', () => {
    const { rerender } = render(page());
    fireEvent.pointerDown(nimbo(), touch(1, 0, 0));
    fireEvent.pointerMove(nimbo(), touch(1, 40, -30));
    rerender(page(true));
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
    rerender(page(false));
    expect(nimbo()).toHaveAttribute('data-mood', 'held');
    rerender(page(true));
    fireEvent.pointerUp(nimbo(), touch(1, 40, -30));
    expect(nimbo()).toHaveAttribute('data-mood', 'cheering');
  });

  it('sets no timer for a moving pointer, and sleeps 45 seconds after the last move', () => {
    render(page());
    const timers = vi.spyOn(window, 'setTimeout');
    for (let move = 0; move < 50; move += 1) {
      fireEvent.pointerMove(window, { clientX: move, clientY: 5 });
    }
    expect(timers).not.toHaveBeenCalled();
    pass(SLEEPS_AFTER_MS - 1_000);
    fireEvent.pointerMove(window, { clientX: 9, clientY: 9 });
    pass(SLEEPS_AFTER_MS - 1_000);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
    pass(1_100);
    expect(nimbo()).toHaveAttribute('data-mood', 'asleep');
  });

  function strokeIt() {
    for (const clientX of [10, 30, 10, 30, 10, 30]) {
      fireEvent.pointerMove(nimbo(), { pointerId: 1, clientX, clientY: 10 });
    }
  }

  it('is glad of a stroke, which stops neither the rain nor a cheer', () => {
    const { rerender } = render(page());
    strokeIt();
    expect(nimbo()).toHaveAttribute('data-mood', 'happy');
    pass(2_000);
    for (let poke = 0; poke < POKES_TO_RAIN; poke += 1) fireEvent.click(nimbo());
    strokeIt();
    expect(nimbo()).toHaveAttribute('data-mood', 'stormy');
    pass(6_000);
    rerender(page(true));
    strokeIt();
    fireEvent.click(nimbo());
    expect(nimbo()).toHaveAttribute('data-mood', 'cheering');
  });

  it('falls asleep also after a mood that outlasted the wait', () => {
    const { rerender } = render(page(true));
    pass(SLEEPS_AFTER_MS + 100);
    rerender(page(false));
    pass(SLEEPS_AFTER_MS);
    expect(nimbo()).toHaveAttribute('data-mood', 'asleep');
  });

  it('leaves the task box its focus and its text', () => {
    render(page());
    box.current!.focus();
    fireEvent.input(box.current!, { target: { value: 'Fix the build' } });
    pass(SLEEPS_AFTER_MS + 100);
    expect(box.current).toHaveFocus();
    expect(box.current).toHaveValue('Fix the build');
  });

  describe('on a page with little else', () => {
    const alone = (rest: 'stormy' | 'asleep') => (
      <LocaleProvider>
        <Nimbo standing rest={rest} />
      </LocaleProvider>
    );

    it.each(['stormy', 'asleep'] as const)('is %s, glad of a poke, and %s again', (rest) => {
      render(alone(rest));
      expect(nimbo()).toHaveAttribute('data-mood', rest);
      fireEvent.pointerMove(window, { clientX: 9, clientY: 9 });
      pass(SLEEPS_AFTER_MS * 2);
      expect(nimbo()).toHaveAttribute('data-mood', rest);
      fireEvent.click(nimbo());
      expect(nimbo()).toHaveAttribute('data-mood', 'happy');
      pass(3_000);
      expect(nimbo()).toHaveAttribute('data-mood', rest);
    });

    it('has the rain give way to a rainbow after fast pokes', () => {
      render(alone('stormy'));
      for (let poke = 0; poke < POKES_TO_RAIN; poke += 1) fireEvent.click(nimbo());
      expect(nimbo()).toHaveAttribute('data-mood', 'rainbow');
      pass(5_000);
      expect(nimbo()).toHaveAttribute('data-mood', 'stormy');
    });
  });
});
