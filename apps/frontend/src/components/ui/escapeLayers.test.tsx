// @vitest-environment jsdom
import { cleanup, fireEvent, render } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { pushLayer, useEscape } from './escapeLayers';

type Level = Parameters<typeof useEscape>[1];

function Layer({ level, take, open = true }: { level: Level; take: () => void; open?: boolean }) {
  useEscape(open, level, take);
  return null;
}

const escape = (more = {}) => fireEvent.keyDown(document.body, { key: 'Escape', ...more });

afterEach(cleanup);

it('gives one press to one layer: a popup before a pane, a pane before the page', () => {
  const taken: string[] = [];
  const layers = (popup: boolean, pane: boolean) => (
    <>
      <Layer level="popup" open={popup} take={() => void taken.push('popup')} />
      <Layer level="pane" open={pane} take={() => void taken.push('pane')} />
      <Layer level="page" take={() => void taken.push('page')} />
    </>
  );
  const { rerender } = render(layers(true, true));
  escape();
  rerender(layers(false, true));
  escape();
  rerender(layers(false, false));
  escape();
  expect(taken).toEqual(['popup', 'pane', 'page']);
});

it('asks the pane opened last first', () => {
  const [first, last] = [vi.fn(), vi.fn()];
  const { rerender } = render(<Layer level="pane" take={first} />);
  rerender(
    <>
      <Layer level="pane" take={first} />
      <Layer key="last" level="pane" take={last} />
    </>,
  );
  escape();
  expect([first.mock.calls.length, last.mock.calls.length]).toEqual([0, 1]);
});

it('asks a part of a pane before the pane, though React opens the part first', () => {
  const [pane, part] = [vi.fn(), vi.fn()];
  function Pane({ children }: { children: ReactNode }) {
    useEscape(true, 'pane', pane);
    return <>{children}</>;
  }
  render(
    <Pane>
      <Layer level="part" take={part} />
    </Pane>,
  );
  escape();
  expect([part.mock.calls.length, pane.mock.calls.length]).toEqual([1, 0]);
});

it('lets the rest of the window hear an Escape that a pane has taken', () => {
  const heard = vi.fn((event: KeyboardEvent) => event.defaultPrevented);
  render(<Layer level="pane" take={() => {}} />);
  window.addEventListener('keydown', heard);
  escape();
  window.removeEventListener('keydown', heard);
  expect(heard).toHaveReturnedWith(true);
});

it('takes a layer off once, and never another in its place', () => {
  const take = vi.fn();
  const leave = pushLayer({ level: 'pane', take: () => {} });
  render(<Layer level="pane" take={take} />);
  leave();
  leave();
  escape();
  expect(take).toHaveBeenCalledOnce();
});

it('leaves alone an Escape that ends the composing of a character, and one a control has used', () => {
  const take = vi.fn();
  const { container } = render(<Layer level="page" take={take} />);
  escape({ isComposing: true });
  container.addEventListener('keydown', (event) => event.preventDefault());
  fireEvent.keyDown(container, { key: 'Escape' });
  expect(take).not.toHaveBeenCalled();
});
