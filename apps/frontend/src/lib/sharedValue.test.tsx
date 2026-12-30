// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { createContext, memo, Suspense, useCallback, useContext, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, expect, it, vi } from 'vitest';

import { unshared, useShared, useSharedValue, type Shared } from './sharedValue';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const Count = createContext<Shared<number>>(unshared(-1));
const drawn = { reader: 0, between: 0 };

function Reader() {
  drawn.reader += 1;
  return <p>{`count ${useSharedValue(useContext(Count))}`}</p>;
}
const Between = memo(() => {
  drawn.between += 1;
  return <Reader />;
});
Between.displayName = 'Between';
const given = new Set<Shared<number>>();

function Provide({ count, children }: { count: number; children: ReactNode }) {
  const shared = useShared(count);
  given.add(shared);
  return <Count.Provider value={shared}>{children}</Count.Provider>;
}

it('gives its readers each value through one object, and draws nothing between them', () => {
  const inside = <Between />;
  const { rerender } = render(<Provide count={1}>{inside}</Provide>);
  expect(screen.getByText('count 1')).toBeInTheDocument();
  rerender(<Provide count={2}>{inside}</Provide>);

  expect(screen.getByText('count 2')).toBeInTheDocument();
  expect(given.size).toBe(1);
  expect(drawn).toEqual({ reader: 2, between: 1 });

  rerender(<Provide count={2}>{inside}</Provide>);
  expect(drawn.reader).toBe(2);
});

it('has the value of its context outside the provider', () => {
  render(<Reader />);
  expect(screen.getByText('count -1')).toBeInTheDocument();
});

it('shows a new value before the paint, in a reader that comes with it', async () => {
  // As a page draws. `act` runs what comes after the paint before anything can be read.
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', false);
  const place = document.body.appendChild(document.createElement('div'));
  const drawings: (string | null)[] = [];
  const watch = new MutationObserver(() => drawings.push(place.textContent));
  watch.observe(place, { subtree: true, childList: true, characterData: true });
  const root = createRoot(place);

  root.render(<Provide count={1}>none</Provide>);
  await vi.waitFor(() => expect(drawings).toEqual(['none']));
  // Alone: with another reader, which is told of the change, React runs the effects of all early.
  root.render(
    <Provide count={2}>
      <Reader />
    </Provide>,
  );
  await vi.waitFor(() => expect(drawings.at(-1)).toBe('count 2'));
  expect(drawings).toEqual(['none', 'count 2']);

  watch.disconnect();
  root.unmount();
  place.remove();
});

it('has the newest value when it is shown again after the value changed', () => {
  const inside = <Reader />;
  const pending = new Promise(() => undefined);
  const Rest = ({ there }: { there: boolean }) => {
    if (!there) throw pending;
    return null;
  };
  const page = (count: number, there: boolean) => (
    <Provide count={count}>
      <Suspense fallback="waits">
        {inside}
        <Rest there={there} />
      </Suspense>
    </Provide>
  );
  const { rerender } = render(page(1, true));
  rerender(page(1, false));
  expect(screen.getByText('count 1')).not.toBeVisible();
  rerender(page(2, false));
  rerender(page(2, true));

  expect(screen.getByText('count 2')).toBeVisible();
});

it('draws a reader again only when what it takes from the value is another', () => {
  let drawings = 0;
  function Rest({ by }: { by: number }) {
    drawings += 1;
    return <p>{`rest ${useSharedValue(useContext(Count), (count) => count % by)}`}</p>;
  }
  const [halves, quarters] = [<Rest key="rest" by={2} />, <Rest key="rest" by={4} />];
  const { rerender } = render(<Provide count={1}>{halves}</Provide>);
  rerender(<Provide count={7}>{halves}</Provide>);
  expect(drawings).toBe(1);
  expect(screen.getByText('rest 1')).toBeInTheDocument();
  // It takes something else, and the value changes after that.
  rerender(<Provide count={7}>{quarters}</Provide>);
  expect(screen.getByText('rest 3')).toBeInTheDocument();
  rerender(<Provide count={9}>{quarters}</Provide>);
  expect(screen.getByText('rest 1')).toBeInTheDocument();
  expect(drawings).toBe(3);
});

it('can hold a function', () => {
  const Times = createContext<Shared<(count: number) => number>>(unshared((count) => count));
  function Six() {
    const times = useSharedValue(useContext(Times));
    return <p>{`six ${times(6)}`}</p>;
  }
  const inside = <Six />;
  function Factor({ by, children }: { by: number; children: ReactNode }) {
    const times = useCallback((count: number) => count * by, [by]);
    return <Times.Provider value={useShared(times)}>{children}</Times.Provider>;
  }
  const { rerender } = render(<Factor by={2}>{inside}</Factor>);
  expect(screen.getByText('six 12')).toBeInTheDocument();
  rerender(<Factor by={3}>{inside}</Factor>);
  expect(screen.getByText('six 18')).toBeInTheDocument();
});
