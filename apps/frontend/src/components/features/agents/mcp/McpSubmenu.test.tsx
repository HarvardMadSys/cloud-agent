// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { McpSubmenu } from './McpSubmenu';
import type { McpChoice } from './useComposerMcp';

afterEach(cleanup);

function servers(count: number): McpChoice[] {
  return Array.from({ length: count }, (_, index) => ({
    connection: { id: index + 1, label: `Server ${index + 1}` },
    selected: false,
    toolCount: 1,
    busy: false,
    blocked: false,
  }));
}

function submenu(props: Partial<Parameters<typeof McpSubmenu>[0]> = {}) {
  return (
    <McpSubmenu
      choices={[]}
      loading={false}
      error={null}
      onToggle={vi.fn()}
      onRetry={vi.fn()}
      {...props}
    />
  );
}

it('offers search from six servers on', () => {
  const { rerender } = render(submenu({ choices: servers(5) }));
  expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
  expect(screen.getAllByRole('switch')).toHaveLength(5);

  rerender(submenu({ choices: servers(6) }));
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'server 6' } });
  expect(screen.getAllByRole('switch')).toHaveLength(1);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'nothing' } });
  expect(screen.getByText('No server matches.')).toBeInTheDocument();

  rerender(submenu({ choices: servers(5) }));
  expect(screen.getByRole('searchbox')).toHaveValue('nothing');
});

it('marks a server with the whole first character of its label', () => {
  const [choice] = servers(1);
  const connection = { ...choice.connection, label: '🚀 Deploys' };
  render(submenu({ choices: [{ ...choice, connection }] }));
  expect(screen.getByText('🚀')).toBeInTheDocument();
});

it('makes adding a server the main action while there is none', () => {
  const { rerender } = render(submenu());
  expect(screen.getByText('No MCP servers connected yet.')).toBeInTheDocument();
  const add = screen.getByRole('link', { name: 'Add MCP server' });
  expect(add).toHaveAttribute('href', '/settings/plugins');
  expect(add).toHaveClass('ui-button-primary');

  rerender(submenu({ choices: servers(1) }));
  expect(screen.getByRole('link', { name: 'Add MCP server' })).not.toHaveClass('ui-button-primary');
});

it('does not say there is no server before the list is read, or when it cannot be', () => {
  const { rerender } = render(submenu({ loading: true }));
  expect(screen.queryByText('No MCP servers connected yet.')).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Add MCP server' })).not.toBeInTheDocument();
  rerender(submenu({ error: 'Could not read the servers.' }));
  expect(screen.queryByText('No MCP servers connected yet.')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
});
