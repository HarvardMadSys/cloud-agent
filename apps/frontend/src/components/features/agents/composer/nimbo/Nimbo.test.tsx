// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { Nimbo } from './Nimbo';
import { POKES_TO_RAIN, SLEEPS_AFTER_MS } from './useNimbo';

const box = createRef<HTMLTextAreaElement>();

function page(cheering = false) {
  return (
    <LocaleProvider>
      <textarea ref={box} aria-label="Task" />
      <Nimbo taskBox={box} cheering={cheering} />
    </LocaleProvider>
  );
}

const nimbo = () => screen.getByRole('button', { name: 'Play with Nimbo' });
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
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
    fireEvent.click(nimbo());
    pass(2_000);
    expect(nimbo()).toHaveAttribute('data-mood', 'calm');
  });

  it('leaves the task box its focus and its text', () => {
    render(page());
    box.current!.focus();
    fireEvent.input(box.current!, { target: { value: 'Fix the build' } });
    pass(SLEEPS_AFTER_MS + 100);
    expect(box.current).toHaveFocus();
    expect(box.current).toHaveValue('Fix the build');
  });
});
