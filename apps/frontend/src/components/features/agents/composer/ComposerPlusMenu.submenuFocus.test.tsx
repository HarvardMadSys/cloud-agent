// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import type { McpChoice } from '../mcp/useComposerMcp';
import { ComposerPlusMenu } from './ComposerPlusMenu';
import { loadPopupParts } from '@/test/popupParts';

beforeAll(loadPopupParts);

// Where focus is in the MCP list as it opens, loads and changes. Escape only
// works while focus is inside the menu.

afterEach(cleanup);

type Mcp = Parameters<typeof ComposerPlusMenu>[0]['mcp'];

function servers(count: number): McpChoice[] {
  return Array.from({ length: count }, (_, index) => ({
    connection: { id: index + 1, label: `Server ${index + 1}` },
    selected: false,
    toolCount: 1,
    busy: false,
    blocked: false,
  }));
}

function menu(mcp: Partial<Mcp>) {
  return (
    <ComposerPlusMenu
      onFiles={vi.fn()}
      onOpenSkills={vi.fn()}
      skillSummary="0"
      goalSummary=""
      onOpenGoal={vi.fn()}
      mcp={{
        choices: [],
        loading: false,
        error: null,
        count: 0,
        reload: vi.fn(),
        toggle: vi.fn(),
        ...mcp,
      }}
    />
  );
}

function openList(mcp: Partial<Mcp>) {
  const view = render(menu(mcp));
  fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'MCP servers' }));
  return (next: Partial<Mcp>) => view.rerender(menu(next));
}

const back = () => screen.getByRole('button', { name: /Back/ });

function expectEscapeGoesBack() {
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
  expect(screen.getByRole('menuitem', { name: 'MCP servers' })).toHaveFocus();
}

describe('focus in the MCP list', () => {
  it('starts on the first server’s switch without a search field', () => {
    openList({ choices: servers(2) });
    expect(screen.getByRole('switch', { name: 'Server 1' })).toHaveFocus();
  });

  it.each([
    [2, () => screen.getByRole('switch', { name: 'Server 1' })],
    [6, () => screen.getByRole('searchbox')],
    [0, back],
  ])('moves on from Back once a list of %i servers has loaded', (count, target) => {
    const update = openList({ loading: true });
    expect(back()).toHaveFocus();
    update({ choices: servers(count) });
    expect(target()).toHaveFocus();
  });

  it('stays where the user put it while the list loaded', () => {
    const update = openList({ loading: true });
    const plus = screen.getByRole('button', { name: 'Add to message' });
    plus.focus();
    update({ choices: servers(2) });
    expect(plus).toHaveFocus();
    cleanup();

    const updateAgain = openList({ loading: true });
    screen.getByRole('button', { name: 'Add to message' }).focus();
    back().focus();
    updateAgain({ choices: servers(2) });
    expect(back()).toHaveFocus();
  });

  it('stays in the search field and its text when the list shrinks below six', () => {
    const update = openList({ choices: servers(6) });
    const search = screen.getByRole('searchbox');
    fireEvent.change(search, { target: { value: 'server 1' } });
    update({ choices: servers(5) });
    expect(search).toHaveFocus();
    expect(search).toHaveValue('server 1');
    expect(screen.getAllByRole('switch')).toHaveLength(1);
    expectEscapeGoesBack();
  });

  it('returns to Back when an update removes the focused Add link', () => {
    const update = openList({ choices: servers(1) });
    screen.getByRole('link', { name: 'Add MCP server' }).focus();
    update({ choices: [] });
    expect(back()).toHaveFocus();
    expectEscapeGoesBack();
  });

  it('comes back to the list after a retry removed the button that asked for it', () => {
    const update = openList({ error: 'Could not read the servers.' });
    screen.getByRole('button', { name: 'Retry' }).focus();
    update({ loading: true });
    expect(back()).toHaveFocus();
    update({ choices: servers(1) });
    expect(screen.getByRole('switch', { name: 'Server 1' })).toHaveFocus();
  });
});
