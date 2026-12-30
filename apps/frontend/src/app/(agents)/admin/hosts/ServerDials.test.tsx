// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ServerDials } from './ServerDials';
import type { ServerEntry } from './serverEntry';
import type { ServerLoad } from './serverLoad';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const load = (over: Partial<ServerLoad> = {}): ServerLoad => ({
  slots: { text: '3 / 8', title: 'Turns in words.', running: 3, limit: 8 },
  cpu: { text: '41%', share: 0.41, title: 'CPU in words.' },
  memory: { text: '86%', share: 0.86, title: 'Memory in words.' },
  stale: false,
  ...over,
});

function card(over: Partial<ServerEntry> = {}) {
  const server: ServerEntry = {
    id: 'alloc-1',
    name: 'node-a',
    source: 'CloudLab',
    status: () => 'Online',
    selected: false,
    sandboxes: { running: 1, stopped: 0 },
    load: load(),
    open: true,
    making: false,
    ...over,
  };
  render(<ServerDials servers={[server]} />);
  const list = screen.getByRole('list', { name: 'Server inventory' });
  return within(list).getByRole('listitem', { name: 'node-a' });
}

const middle = (element: HTMLElement) =>
  element.querySelector('svg')?.parentElement?.querySelector(':scope > span')?.textContent;

describe('a group of machines', () => {
  const nodes = ['one', 'two'].map((name, index) => ({
    id: `id-${name}`,
    name,
    host: index === 0 ? 'host-one' : null,
    status: index === 0 ? 'Online' : 'Awaiting agent',
    sandboxes: { running: 0, stopped: index === 0 ? 4 : 0 },
    load:
      index === 0 ? load({ slots: { text: '2 / 4', title: null, running: 2, limit: 4 } }) : null,
    open: index === 0,
  }));

  it('lists every machine with its own figures, beside those of the group', () => {
    const element = card({ nodes });
    const shown = within(element);
    expect(shown.getByText('Top CPU')).toBeInTheDocument();
    expect(shown.getByText('Top memory')).toBeInTheDocument();
    expect(shown.getByText('3 of 8')).toBeInTheDocument();
    const list = within(shown.getByRole('list', { name: 'Nodes of node-a' }));
    const one = within(list.getByRole('listitem', { name: 'one' }));
    for (const text of ['Online', '4 sandboxes stopped', '2 of 4', '41%', '86%'])
      expect(one.getByText(text)).toBeInTheDocument();
    expect(one.getByRole('link', { name: 'one' })).toHaveAttribute(
      'href',
      '/admin/servers/host-one',
    );
    const two = within(list.getByRole('listitem', { name: 'two' }));
    expect(two.getByText('Awaiting agent')).toBeInTheDocument();
    expect(two.getByText('No sandboxes')).toBeInTheDocument();
    expect(two.getAllByText('not measured')).toHaveLength(2);
    // Nothing has reported from it, so its link leads to the group.
    expect(two.getByRole('link', { name: 'two' })).toHaveAttribute(
      'href',
      '/admin/servers/alloc-1',
    );
  });

  it("says what a machine's own figure and status mean", () => {
    const warming = load({
      cpu: { text: 'Warming up', share: null, title: 'The first reading comes with the next.' },
      slots: { text: '0 / 4', title: 'It could not start.', running: 0, limit: 4 },
    });
    const element = card({ nodes: [{ ...nodes[0], load: warming }, nodes[1]] });
    const one = within(within(element).getByRole('listitem', { name: 'one' }));
    expect(one.getByText('Warming up')).toBeInTheDocument();
    const turns = one.getByText('0 of 4');
    document.elementsFromPoint = () => [turns, turns.closest('li')!, element];
    fireEvent.pointerMove(element);
    expect(element).toHaveAttribute('title', 'It could not start.');
    fireEvent.pointerLeave(element);
    expect(element).not.toHaveAttribute('title');
  });

  it("draws the machine under the pointer in the group's dial", () => {
    const element = card({ nodes });
    document.elementsFromPoint = () => [
      within(element).getByRole('listitem', { name: 'one', hidden: true }),
    ];
    fireEvent.pointerMove(element);
    expect(middle(element)).toBe('2of 4');
    expect(within(element).queryByText('Top CPU')).not.toBeInTheDocument();
    fireEvent.pointerLeave(element);
    expect(middle(element)).toBe('3of 8');
  });
});

describe("a server's card", () => {
  it('says in words what its dial draws, and links to its page', () => {
    const shown = within(card({ selected: true, warning: 'Renewal was refused.' }));
    expect(shown.getByRole('link', { name: 'node-a' })).toHaveAttribute(
      'href',
      '/admin/servers/alloc-1',
    );
    const words = ['Online', 'CloudLab', 'New sandboxes start here', '3 of 8', '41%', '86%'];
    for (const text of [...words, 'Renewal was refused.', '1 sandbox running', 'No lease'])
      expect(shown.getByText(text)).toBeInTheDocument();
  });

  it('leads from its warning to the account that it is about', () => {
    const shown = within(card({ warning: 'Not renewed.', warningHref: '/accounts' }));
    expect(shown.getByRole('link', { name: 'Open the account' })).toHaveAttribute(
      'href',
      '/accounts',
    );
  });

  it('marks a machine that is nearly full, and only that figure', () => {
    const shown = within(card());
    expect(shown.getByText('86%')).toHaveClass('text-status-warning');
    expect(shown.getByText('41%')).not.toHaveClass('text-status-warning');
  });

  it('shows no figure that nobody measured, and never a zero', () => {
    const element = card({ load: null, sandboxes: null });
    expect(within(element).getAllByText('Not measured')).toHaveLength(2);
    expect(within(element).getByText('None')).toBeInTheDocument();
    expect(within(element).getByText('Sandboxes not read')).toBeInTheDocument();
    expect(middle(element)).toBe('–');
    expect(element.textContent).not.toContain('0');
  });

  it('counts the turns of a server without a limit', () => {
    const slots = { text: '2 in use', title: null, running: 2, limit: null };
    const element = card({ load: load({ slots }) });
    expect(within(element).getByText('2 in use')).toBeInTheDocument();
    expect(middle(element)).toBe('2running');
  });

  it('shows the ring under the pointer in the middle, with its reading in full', () => {
    const element = card();
    expect(middle(element)).toBe('3of 8');
    const ring = element.querySelector('svg [data-part="memory"]') as Element;
    document.elementsFromPoint = () => [ring];
    fireEvent.pointerMove(element);
    expect(middle(element)).toBe('86%Memory');
    expect(element).toHaveAttribute('title', 'Memory in words.');
    fireEvent.pointerLeave(element);
    expect(middle(element)).toBe('3of 8');
    expect(element).not.toHaveAttribute('title');
  });

  it('leaves the dial alone under a finger', () => {
    const element = card();
    document.elementsFromPoint = () => [element.querySelector('[data-part="cpu"]') as Element];
    const touch = new Event('pointermove', { bubbles: true });
    Object.assign(touch, { pointerType: 'touch' });
    fireEvent(element, touch);
    expect(middle(element)).toBe('3of 8');
  });
});
