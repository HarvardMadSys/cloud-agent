// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useDismissOutside } from './useDismissOutside';

afterEach(cleanup);

function Popup({
  close,
  open = true,
  focus,
}: {
  close: () => void;
  open?: boolean;
  focus?: false;
}) {
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  useDismissOutside(open, [panel, trigger], close, { focus });
  return (
    <>
      <label htmlFor="trigger">Its label</label>
      <button id="trigger" ref={trigger} type="button">
        Trigger
      </button>
      <div ref={panel}>
        <button type="button">Inside</button>
      </div>
      <label htmlFor="other">Another label</label>
      <input id="other" />
      <button type="button" onPointerDown={(event) => event.stopPropagation()}>
        Outside
      </button>
    </>
  );
}

const inside = () => screen.getByRole('button', { name: 'Inside' });
const outside = () => screen.getByRole('button', { name: 'Outside' });

describe('useDismissOutside', () => {
  it('closes on a press or on focus outside, and leaves focus there', () => {
    const close = vi.fn();
    render(<Popup close={close} />);
    fireEvent.pointerDown(outside());
    expect(close).toHaveBeenCalledTimes(1);
    act(() => outside().focus());
    expect(close).toHaveBeenCalledTimes(2);
    expect(outside()).toHaveFocus();
    fireEvent.pointerDown(screen.getByText('Another label'));
    expect(close).toHaveBeenCalledTimes(3);
  });

  it('stays open for its own parts, and for a label whose click is the trigger’s', () => {
    const close = vi.fn();
    render(<Popup close={close} />);
    for (const part of [inside(), screen.getByRole('button', { name: 'Its label' })]) {
      fireEvent.pointerDown(part);
      act(() => part.focus());
    }
    fireEvent.pointerDown(screen.getByText('Its label'));
    expect(close).not.toHaveBeenCalled();
  });

  it('closes on a press alone where another field may have focus', () => {
    const close = vi.fn();
    render(<Popup close={close} focus={false} />);
    act(() => outside().focus());
    expect(close).not.toHaveBeenCalled();
    fireEvent.pointerDown(outside());
    expect(close).toHaveBeenCalledTimes(1);
  });

  it('listens only while open', () => {
    const close = vi.fn();
    const { rerender } = render(<Popup close={close} open={false} />);
    fireEvent.pointerDown(outside());
    rerender(<Popup close={close} />);
    rerender(<Popup close={close} open={false} />);
    fireEvent.pointerDown(outside());
    act(() => outside().focus());
    expect(close).not.toHaveBeenCalled();
  });
});
