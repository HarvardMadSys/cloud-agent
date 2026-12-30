// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { useContext } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { RoomAsked, RoomUnder } from '@/components/ui/anchoredPopover';
import { ComposerRoom } from './composerFrame';
import { NewTaskFrame, NewTaskHeading, roomHoldingBox, roomOver } from './NewTaskHeading';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('NewTaskHeading', () => {
  it('says what becomes of a task on a first visit, in Scratch and in a repository', () => {
    const { rerender } = render(<NewTaskHeading avatar={null} temporary={false} firstVisit />);
    expect(screen.getByText(/works on a copy of your repository/)).toBeVisible();

    rerender(<NewTaskHeading avatar={null} temporary firstVisit />);
    expect(screen.getByText('An agent does it for you, in the cloud.')).toBeVisible();
    expect(screen.queryByText(/repository/)).toBeNull();
  });

  it('is the heading alone for a returning reader', () => {
    const { container } = render(
      <NewTaskHeading avatar={null} temporary={false} firstVisit={false} />,
    );
    expect(screen.getByRole('heading', { name: 'What shall we build?' })).toBeVisible();
    expect(container.querySelector('p')).toBeNull();
  });
});

it('places the column in a pane of a new height before a popover measures the box', () => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  );
  let height = 800;
  let asked: RoomUnder | undefined;
  function Popover() {
    asked = useContext(ComposerRoom);
    return null;
  }
  const { container } = render(<div />);
  const pane = container.appendChild(document.createElement('div'));
  Object.defineProperty(pane, 'clientHeight', { get: () => height });
  const over = () => pane.querySelector('section')!.style.paddingTop;
  const measured: string[] = [];
  const room: RoomUnder = {
    raise: () => {
      measured.push(over());
      return 0;
    },
    release: () => {},
  };
  render(
    <NewTaskFrame room={room}>
      <Popover />
    </NewTaskFrame>,
    { container: pane },
  );
  asked!.raise({} as RoomAsked);
  height = 400;
  asked!.raise({} as RoomAsked);
  expect(measured).toEqual([`${roomOver(800, 0, 0)}px`, `${roomOver(400, 0, 0)}px`]);
});

// The room over New task's column: half of what the pane has left after the
// 48px kept over the column and the 14% kept under it, in whole pixels.
describe('roomOver', () => {
  it('shares what the pane has left, with more kept under the column than over it', () => {
    // 855 - 48 - 120 (14%) - 419 = 268 left.
    expect(roomOver(855, 419, 48)).toBe(134);
  });

  it('is a whole number of pixels when an odd number is left', () => {
    expect(roomOver(856, 419, 48)).toBe(134);
    expect(roomOver(640, 419, 24)).toBe(53);
    expect(Number.isInteger(roomOver(701, 333, 24))).toBe(true);
  });

  it('is none for a column that does not fit, which then starts at the top', () => {
    expect(roomOver(640, 900, 24)).toBe(0);
    expect(roomOver(300, 419, 24)).toBe(0);
  });

  it('keeps at least 32px under the column in a short pane', () => {
    expect(roomOver(200, 100, 24)).toBe(22);
  });

  it('keeps the heading where it was as the task box grows with its text', () => {
    // 72px of text grow downward, into the room under the column.
    expect(roomOver(855, 419 + 72, 48, 72)).toBe(134);
    // Once that is used, the column moves up rather than off the pane.
    expect(roomOver(855, 419 + 200, 48, 200)).toBe(68);
    expect(roomOver(855, 419 + 300, 48, 300)).toBe(0);
  });
});

// Where the box is in the pane: the padding over the column, the room, and what is over the box.
describe('roomHoldingBox', () => {
  const placed = { above: 173, box: 150, below: 98 };
  const boxAt = (now: typeof placed, written = 0) =>
    24 + roomHoldingBox(685, placed, now, 24, written) + now.above;

  it('is the room over the column as it was placed', () => {
    expect(roomHoldingBox(685, placed, placed, 24)).toBe(roomOver(685, 421, 24));
  });

  it('keeps the box where it is when steps arrive under it', () => {
    expect(boxAt({ ...placed, below: 340 })).toBe(boxAt(placed));
    expect(boxAt({ ...placed, below: 0 })).toBe(boxAt(placed));
  });

  it('takes the room of a longer line over the box from over the column', () => {
    expect(boxAt({ ...placed, above: 173 + 22 })).toBe(boxAt(placed));
  });

  it('moves the box down only by what the room over the column cannot take', () => {
    const room = roomHoldingBox(685, placed, placed, 24);
    expect(boxAt({ ...placed, above: 173 + room + 40 })).toBe(boxAt(placed) + 40);
  });

  it('still lets the text of a long task use the room under the column first', () => {
    const now = { ...placed, box: 150 + 200 };
    expect(roomHoldingBox(685, placed, now, 24, 200)).toBe(roomOver(685, 421 + 200, 24, 200));
  });
});
