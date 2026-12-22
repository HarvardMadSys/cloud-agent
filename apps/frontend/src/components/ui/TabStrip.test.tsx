// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { useState } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { TabStrip } from './TabStrip';

afterEach(cleanup);

const ITEMS = [
  { value: 'a', label: 'First' },
  { value: 'b', label: 'Second' },
  { value: 'c', label: 'Third' },
] as const;

function Tabs({ disabled }: { disabled?: boolean }) {
  const [current, setCurrent] = useState<string>('a');
  return (
    <TabStrip
      kind="tab"
      idPrefix="view"
      label="Views"
      items={ITEMS}
      current={current}
      onChange={setCurrent}
      disabled={disabled}
    />
  );
}

const tab = (name: string) => screen.getByRole('tab', { name });

describe('TabStrip', () => {
  it('names its tabs and panels, and keeps only the current tab in the tab order', () => {
    render(<Tabs />);
    expect(screen.getByRole('tablist', { name: 'Views' })).toBeInTheDocument();
    expect(tab('First')).toHaveAttribute('id', 'view-tab-a');
    expect(tab('First')).toHaveAttribute('aria-controls', 'view-panel-a');
    expect(tab('First')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getAllByRole('tab').map((item) => item.tabIndex)).toEqual([0, -1, -1]);
    fireEvent.click(tab('Third'));
    expect(tab('Third')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getAllByRole('tab').map((item) => item.tabIndex)).toEqual([-1, -1, 0]);
  });

  it('moves with the arrow keys, Home and End, round the ends', () => {
    render(<Tabs />);
    tab('First').focus();
    for (const [key, name] of [
      ['ArrowRight', 'Second'],
      ['ArrowLeft', 'First'],
      ['ArrowLeft', 'Third'],
      ['ArrowRight', 'First'],
      ['End', 'Third'],
      ['Home', 'First'],
    ]) {
      expect(fireEvent.keyDown(document.activeElement!, { key })).toBe(false);
      expect(tab(name)).toHaveFocus();
      expect(tab(name)).toHaveAttribute('aria-selected', 'true');
    }
    // Left to the page, which these scroll, and to the browser, whose Back this is.
    expect(fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' })).toBe(true);
    expect(fireEvent.keyDown(document.activeElement!, { key: 'ArrowLeft', altKey: true })).toBe(
      true,
    );
    expect(tab('First')).toHaveFocus();
  });

  it('can be disabled', () => {
    render(<Tabs disabled />);
    for (const item of screen.getAllByRole('tab')) expect(item).toBeDisabled();
  });

  it('is a group of pressed buttons, or a named part of the page', () => {
    const strip = (landmark: boolean) => (
      <TabStrip
        kind="pressed"
        landmark={landmark}
        label="Level"
        items={ITEMS}
        current="b"
        onChange={() => undefined}
      />
    );
    const { rerender } = render(strip(false));
    const group = screen.getByRole('group', { name: 'Level' });
    expect(
      within(group)
        .getAllByRole('button')
        .map((button) => button.getAttribute('aria-pressed')),
    ).toEqual(['false', 'true', 'false']);
    rerender(strip(true));
    expect(screen.getByRole('navigation', { name: 'Level' })).toBeInTheDocument();
  });

  it('links to views with their own address and marks the current page', () => {
    render(
      <TabStrip
        kind="link"
        label="People"
        items={[
          { value: 'people', label: 'People', href: '/people' },
          { value: 'teams', label: 'Teams', href: '/teams' },
        ]}
        current="teams"
      />,
    );
    const nav = screen.getByRole('navigation', { name: 'People' });
    expect(within(nav).getByRole('link', { name: 'Teams' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    const people = within(nav).getByRole('link', { name: 'People' });
    expect(people).toHaveAttribute('href', '/people');
    expect(people).not.toHaveAttribute('aria-current');
  });
});
