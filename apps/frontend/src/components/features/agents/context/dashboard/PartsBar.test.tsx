// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { PartsBar, barSpans } from './PartsBar';

afterEach(cleanup);

const SPANS = barSpans(
  [
    { key: 'user', bg: 'bg-a', value: 20 },
    { key: 'tool_results', bg: 'bg-b', value: 30 },
    { key: 'rest', bg: '', value: 10, hatched: true },
  ],
  100,
);

/** Where a segment starts and ends, in percent of the bar, from what it is clipped to. */
function ends(segment: Element): [number, number] {
  const { clipPath } = (segment as HTMLElement).style;
  const [, right, left] = /inset\(0 ([\d.]+)% 0 (?:calc\()?([\d.]+)%/.exec(clipPath)!;
  return [Number(left), 100 - Number(right)];
}

it('draws every part from its start to its end', () => {
  const { container } = render(<PartsBar spans={SPANS} className="" radius={4} />);
  const segments = [...container.querySelectorAll('[data-part]')];
  expect(segments.map(ends)).toEqual([
    [0, 20],
    [20, 50],
    [50, 60],
  ]);
});

it('says which part was pressed and which is pointed at', () => {
  const onPick = vi.fn();
  const onPart = vi.fn();
  const { container } = render(
    <PartsBar spans={SPANS} className="" radius={4} onPick={onPick} onPart={onPart} />,
  );
  const segment = container.querySelector('[data-part="tool_results"]')!;
  fireEvent.click(segment);
  expect(onPick).toHaveBeenCalledWith('tool_results');
  fireEvent.pointerEnter(segment);
  expect(onPart).toHaveBeenLastCalledWith('tool_results');
  fireEvent.pointerLeave(container.firstElementChild!);
  expect(onPart).toHaveBeenLastCalledWith(null);
});

it('fades the other parts while one stands out, and none for a part it does not draw', () => {
  const faded = (dim: string | null) => {
    cleanup();
    const { container } = render(<PartsBar spans={SPANS} className="" radius={4} dim={dim} />);
    return [...container.querySelectorAll('[data-part]')].map((segment) =>
      segment.classList.contains('opacity-25'),
    );
  };
  expect(faded('user')).toEqual([false, true, true]);
  expect(faded('skill')).toEqual([false, false, false]);
  expect(faded(null)).toEqual([false, false, false]);
});
