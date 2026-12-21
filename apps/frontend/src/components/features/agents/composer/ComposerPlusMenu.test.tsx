// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ComposerPlusMenu } from './ComposerPlusMenu';

// Files and Goal share the Add group; Skills and MCP keep their own tool actions.

afterEach(cleanup);

function renderMenu(props: Partial<Parameters<typeof ComposerPlusMenu>[0]> = {}) {
  return render(
    <ComposerPlusMenu
      onOpenSkills={() => {}}
      skillSummary="2"
      goalSummary="Set or view the goal for a long-running task"
      onOpenGoal={() => {}}
      {...props}
    />,
  );
}

function open() {
  fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
  return screen.getByRole('menu');
}

describe('ComposerPlusMenu', () => {
  it('hands the goal row to the caller rather than opening anything itself', () => {
    const onOpenGoal = vi.fn();
    renderMenu({ onOpenGoal });
    fireEvent.click(within(open()).getByRole('menuitem', { name: /Goal/ }));
    expect(onOpenGoal).toHaveBeenCalledTimes(1);
  });

  it('opens on arrow-down from the trigger and returns focus on Escape', async () => {
    renderMenu();
    const trigger = screen.getByRole('button', { name: 'Add to message' });
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    await waitFor(() => expect(trigger).toHaveAttribute('aria-expanded', 'false'));
    expect(trigger).toHaveFocus();
  });

  it('omits the groups a caller has nothing for, and shows the goal this message would carry', () => {
    // The job view's follow-up offers no uploads and no MCP connections; the
    // menu shows what it does have instead of growing a second one beside it.
    renderMenu({ goalSummary: 'make `pytest` pass' });
    const menu = within(open());
    expect(menu.queryByRole('menuitem', { name: /Upload files/ })).not.toBeInTheDocument();
    expect(menu.queryByRole('menuitem', { name: /MCP servers/ })).not.toBeInTheDocument();
    expect(menu.queryByRole('menuitem', { name: /Plugins/ })).not.toBeInTheDocument();
    expect(menu.queryByRole('menuitem', { name: /Environment/ })).not.toBeInTheDocument();
    expect(menu.getByRole('menuitem', { name: /Skills/ })).toBeInTheDocument();
    expect(menu.getByRole('menuitem', { name: /Goal/ })).toHaveTextContent('make `pytest` pass');
  });

  it('offers plugins only when the caller provides a plugin action', () => {
    const onOpenPlugins = vi.fn();
    renderMenu({ onOpenPlugins, pluginSummary: '2' });
    const item = within(open()).getByRole('menuitem', { name: /Plugins/ });
    expect(item).toHaveTextContent('2');
    fireEvent.click(item);
    expect(onOpenPlugins).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add to message' })).toHaveFocus();
  });

  it('opens environment settings from the workspace group and keeps the opener focused', () => {
    const onOpenEnvironment = vi.fn();
    renderMenu({ onOpenEnvironment, environmentSummary: 'Development' });
    const item = within(open()).getByRole('menuitem', { name: /Environment/ });
    expect(item).toHaveTextContent('Development');
    expect(item).toHaveAttribute('aria-haspopup', 'dialog');
    fireEvent.click(item);
    expect(onOpenEnvironment).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add to message' })).toHaveFocus();
  });

  it('navigates the grouped rows without stopping on headings', () => {
    renderMenu({ onFiles: vi.fn() });
    const trigger = screen.getByRole('button', { name: 'Add to message' });
    fireEvent.keyDown(trigger, { key: 'ArrowUp' });
    expect(screen.getByRole('menuitem', { name: /Skills/ })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Home' });
    expect(screen.getByRole('menuitem', { name: 'Upload files' })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: /Goal/ })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'End' });
    expect(screen.getByRole('menuitem', { name: /Skills/ })).toHaveFocus();
  });

  it('renders the SSH list inside the one composer panel, with back navigation', () => {
    const ssh = {
      choices: [
        {
          id: 'srv-1',
          name: 'gpu',
          login: 'ubuntu@gpu.example.org:22',
          selected: true,
          blocked: false,
          checkFailed: false,
        },
      ],
      loading: false,
      saving: false,
      error: null,
      count: 1,
      reload: vi.fn(),
      toggle: vi.fn(),
    };
    renderMenu({ ssh });
    fireEvent.click(within(open()).getByRole('menuitem', { name: /SSH servers/ }));
    const panel = screen.getByRole('dialog', { name: 'SSH servers' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    // One card only: the inner list must not draw a second border/background.
    // The embed has no card of its own: exactly one bordered panel is shown.
    expect(panel.querySelectorAll('.shadow-card')).toHaveLength(0);
    expect(within(panel).getByRole('switch', { name: 'gpu' })).toBeChecked();
    fireEvent.click(within(panel).getByRole('button', { name: /Back/ }));
    expect(screen.getByRole('menu')).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /SSH servers/ })).toHaveFocus();
  });

  it('draws a different icon on every row', () => {
    const noop = vi.fn();
    renderMenu({
      onFiles: noop,
      mcp: { choices: [], loading: false, error: null, count: 0, reload: noop, toggle: noop },
      ssh: {
        choices: [],
        loading: false,
        saving: false,
        error: null,
        count: 0,
        reload: noop,
        toggle: noop,
      },
      onOpenPlugins: noop,
      onOpenEnvironment: noop,
    });
    const icons = within(open())
      .getAllByRole('menuitem')
      .map((row) => row.querySelector('svg')?.innerHTML);
    expect(icons).toHaveLength(7);
    expect(new Set(icons).size).toBe(7);
  });

  it('keeps MCP navigation inside the panel and resets it after dismissal', () => {
    renderMenu({
      mcp: { choices: [], loading: false, error: null, count: 0, reload: vi.fn(), toggle: vi.fn() },
    });
    fireEvent.click(within(open()).getByRole('menuitem', { name: 'MCP servers' }));
    const panel = screen.getByRole('dialog', { name: 'MCP servers' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    // No server yet, so no search field: focus starts on the way back.
    const back = within(panel).getByRole('button', { name: /Back/ });
    expect(back).toHaveFocus();
    fireEvent.keyDown(back, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: 'MCP servers' })).toHaveFocus();

    fireEvent.click(screen.getByRole('menuitem', { name: 'MCP servers' }));
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(within(open()).getByRole('menuitem', { name: /Goal/ })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    expect(screen.getByRole('button', { name: 'Add to message' })).toHaveFocus();
  });

  it('offers per-tool permissions from the MCP panel only when the conversation wires them', () => {
    const mcp = {
      choices: [],
      loading: false,
      error: null,
      count: 0,
      reload: vi.fn(),
      toggle: vi.fn(),
    };
    const view = renderMenu({ mcp });
    fireEvent.click(within(open()).getByRole('menuitem', { name: 'MCP servers' }));
    expect(screen.queryByRole('button', { name: 'Tool permissions' })).not.toBeInTheDocument();
    view.unmount();

    const onMcpPermissions = vi.fn();
    renderMenu({ mcp, onMcpPermissions });
    fireEvent.click(within(open()).getByRole('menuitem', { name: 'MCP servers' }));
    fireEvent.click(screen.getByRole('button', { name: 'Tool permissions' }));
    expect(onMcpPermissions).toHaveBeenCalledOnce();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });
});
