// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, createEvent, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { useFileDrop } from './useFileDrop';

afterEach(cleanup);

function Box({ onDrop, disabled = false }: { onDrop: () => void; disabled?: boolean }) {
  const drop = useFileDrop({ disabled, onDrop });
  return (
    <div data-testid="box" data-dropping={drop.dropping} {...drop.handlers}>
      <input />
    </div>
  );
}

const box = () => screen.getByTestId('box');

/** jsdom has no `DragEvent`, so what one carries is set by hand. */
function drag(
  kind: 'dragOver' | 'dragLeave' | 'drop',
  types: string[],
  relatedTarget: Element | null = null,
) {
  const dataTransfer = { types, dropEffect: 'copy' };
  const event = createEvent[kind](box());
  Object.defineProperties(event, {
    dataTransfer: { value: dataTransfer },
    relatedTarget: { value: relatedTarget },
  });
  fireEvent(box(), event);
  return { prevented: event.defaultPrevented, dropEffect: dataTransfer.dropEffect };
}

it('takes files, and shows them over the box until they leave it or land', () => {
  const onDrop = vi.fn();
  render(<Box onDrop={onDrop} />);
  expect(drag('dragOver', ['Files'])).toEqual({ prevented: true, dropEffect: 'copy' });
  expect(box()).toHaveAttribute('data-dropping', 'true');
  drag('dragLeave', ['Files'], screen.getByRole('textbox'));
  expect(box()).toHaveAttribute('data-dropping', 'true');
  drag('dragLeave', ['Files'], document.body);
  expect(box()).toHaveAttribute('data-dropping', 'false');
  drag('dragOver', ['Files']);
  expect(drag('drop', ['Files']).prevented).toBe(true);
  expect(box()).toHaveAttribute('data-dropping', 'false');
  expect(onDrop).toHaveBeenCalledTimes(1);
});

it('leaves a drag of text to the browser', () => {
  const onDrop = vi.fn();
  render(<Box onDrop={onDrop} />);
  expect(drag('dragOver', ['text/plain']).prevented).toBe(false);
  expect(drag('drop', ['text/plain']).prevented).toBe(false);
  expect(box()).toHaveAttribute('data-dropping', 'false');
  expect(onDrop).not.toHaveBeenCalled();
});

it('refuses files while it is disabled, so the browser does not open one in place of the page', () => {
  const onDrop = vi.fn();
  render(<Box onDrop={onDrop} disabled />);
  expect(drag('dragOver', ['Files'])).toEqual({ prevented: true, dropEffect: 'none' });
  expect(box()).toHaveAttribute('data-dropping', 'false');
  expect(drag('drop', ['Files']).prevented).toBe(true);
  expect(onDrop).not.toHaveBeenCalled();
});
