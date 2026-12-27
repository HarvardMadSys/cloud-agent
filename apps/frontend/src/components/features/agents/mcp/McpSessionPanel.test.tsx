// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { McpSessionPanel } from './McpSessionPanel';
import type { McpBindingApi } from '@/lib/api/mcp';

vi.mock('@/lib/api/mcp', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/mcp')>();
  return {
    ...actual,
    getMcpThreadBindings: vi.fn(),
    updateMcpThreadBinding: vi.fn(),
  };
});

import { getMcpThreadBindings, updateMcpThreadBinding } from '@/lib/api/mcp';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';
import { mcpBinding, mcpCapability } from '@/test/mcp';

const mockedBindings = getMcpThreadBindings as unknown as ReturnType<typeof vi.fn>;
const mockedUpdate = updateMcpThreadBinding as unknown as ReturnType<typeof vi.fn>;

const binding: McpBindingApi = mcpBinding({
  connection_id: 3,
  connection_label: 'Team wiki',
  alias: 'wiki',
  selection_pending: true,
  capabilities: [
    mcpCapability('tool', 'search', 'Search pages'),
    mcpCapability('prompt', 'summarize'),
    mcpCapability('resource_template', 'page://{slug}'),
  ],
});

const unavailable: McpBindingApi = {
  ...binding,
  connection_id: 4,
  connection_label: 'Old server',
  alias: 'old',
  selection_pending: false,
  available: false,
  error: 'the credential expired',
  capabilities: [],
};

beforeEach(() => {
  mockedBindings.mockResolvedValue({ bindings: [binding] });
  mockedUpdate.mockImplementation(async (_thread, request) => ({
    bindings: [{ ...binding, ...request, selection_pending: request.use_defaults }],
  }));
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.resetAllMocks();
});

describe('McpSessionPanel', () => {
  it('persists a conversation opt-out immediately while preserving its custom rules', async () => {
    mockedBindings.mockResolvedValue({
      bindings: [{ ...binding, selection_pending: false, tools: { search: 'allow' } }],
    });
    render(<McpSessionPanel threadId="thread-1" />);
    fireEvent.click(await screen.findByRole('switch', { name: /Use Team wiki/ }));
    await waitFor(() =>
      expect(mockedUpdate).toHaveBeenCalledWith(
        'thread-1',
        expect.objectContaining({
          enabled: false,
          tools: { search: 'allow' },
          use_defaults: false,
        }),
      ),
    );
    expect(await screen.findByText('Off for this task')).toBeInTheDocument();
  });

  it('enables a previously empty selection with every tool allowed', async () => {
    mockedBindings.mockResolvedValue({
      bindings: [{ ...binding, enabled: false, selection_pending: false }],
    });
    render(<McpSessionPanel threadId="thread-1" />);
    fireEvent.click(await screen.findByRole('switch', { name: /Use Team wiki/ }));
    await waitFor(() =>
      expect(mockedUpdate).toHaveBeenCalledWith(
        'thread-1',
        expect.objectContaining({ enabled: true, use_defaults: true, tools: {} }),
      ),
    );
  });

  it.each([
    ['chosen tools', { selection_pending: false, tools: { search: 'deny', fetch: 'allow' } }],
    ['only denials', { selection_pending: false, tools: { search: 'deny', fetch: 'deny' } }],
    ['every tool but one', { selection_pending: true, tools: { search: 'deny' } }],
    ['a program', { selection_pending: false, location: 'sandbox', tools: { search: 'deny' } }],
  ] as Array<[string, Partial<McpBindingApi>]>)(
    'changes no permission when it switches a server with %s off and on',
    async (_name, chosen) => {
      const saved = { ...binding, ...chosen };
      mockedBindings.mockResolvedValue({ bindings: [saved] });
      mockedUpdate.mockImplementation(async (_thread, request) => ({
        bindings: [{ ...saved, enabled: request.enabled }],
      }));
      render(<McpSessionPanel threadId="thread-1" />);
      const use = await screen.findByRole('switch', { name: /Use Team wiki/ });
      for (const enabled of [false, true]) {
        fireEvent.click(use);
        await waitFor(() =>
          expect(mockedUpdate).toHaveBeenLastCalledWith('thread-1', {
            connection_id: 3,
            alias: 'wiki',
            enabled,
            use_defaults: saved.selection_pending,
            tools: saved.tools,
            resources: {},
            prompts: {},
          }),
        );
        await waitFor(() => expect(use).toHaveAttribute('aria-checked', String(enabled)));
      }
    },
  );

  it('keeps the denial of a tool the server does not list at the moment', async () => {
    mockedBindings.mockResolvedValue({
      bindings: [{ ...binding, tools: { search: 'allow', remove: 'deny', gone: 'allow' } }],
    });
    render(<McpSessionPanel threadId="thread-1" />);
    fireEvent.click(await screen.findByText('Tools and permissions'));
    expect(screen.queryByRole('radiogroup', { name: 'Policy for remove' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save permissions' }));
    await waitFor(() =>
      expect(mockedUpdate).toHaveBeenCalledWith(
        'thread-1',
        expect.objectContaining({ tools: { search: 'allow', remove: 'deny' } }),
      ),
    );
  });

  it('saves tool, prompt and resource permissions for only the edited server', async () => {
    mockedBindings.mockResolvedValue({ bindings: [binding, unavailable] });
    render(<McpSessionPanel threadId="thread-1" />);
    fireEvent.click(await screen.findByText('Tools and permissions'));
    const group = screen.getByRole('radiogroup', { name: 'Policy for search' });
    expect(within(group).getByRole('radio', { name: 'Allow' })).toBeChecked();
    expect(within(group).queryByRole('radio', { name: 'Confirm' })).not.toBeInTheDocument();
    fireEvent.click(within(group).getByRole('radio', { name: 'Deny' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save permissions' }));
    await waitFor(() =>
      expect(mockedUpdate).toHaveBeenCalledWith('thread-1', {
        connection_id: 3,
        alias: 'wiki',
        enabled: true,
        use_defaults: true,
        tools: { search: 'deny' },
        resources: { 'page://{slug}': 'allow' },
        prompts: { summarize: 'allow' },
      }),
    );
  });

  it('shows a stored confirm rule as Allow, since nothing asks any more, and saves it so', async () => {
    mockedBindings.mockResolvedValue({
      bindings: [{ ...binding, selection_pending: false, tools: { search: 'confirm' } }],
    });
    render(<McpSessionPanel threadId="thread-1" />);
    fireEvent.click(await screen.findByText('Tools and permissions'));
    const group = screen.getByRole('radiogroup', { name: 'Policy for search' });
    expect(within(group).getByRole('radio', { name: 'Allow' })).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Save permissions' }));
    await waitFor(() =>
      expect(mockedUpdate).toHaveBeenCalledWith(
        'thread-1',
        expect.objectContaining({ tools: { search: 'allow' } }),
      ),
    );
  });

  it('keeps unsaved permissions on other servers when one server is saved', async () => {
    const tracker: McpBindingApi = {
      ...binding,
      connection_id: 5,
      connection_label: 'Tracker',
      alias: 'tracker',
    };
    mockedBindings.mockResolvedValue({ bindings: [binding, tracker] });
    mockedUpdate.mockImplementation(async (_thread, request) => ({
      bindings: [binding, tracker].map((item) =>
        item.connection_id === request.connection_id
          ? { ...item, ...request, selection_pending: request.use_defaults }
          : item,
      ),
    }));
    render(<McpSessionPanel threadId="thread-1" />);
    await screen.findByRole('switch', { name: /Use Tracker/ });
    const [wiki, other] = screen.getAllByText('Tools and permissions').map((summary) => {
      fireEvent.click(summary);
      return summary.closest('details')!;
    });
    const search = (server: HTMLElement, policy: string) =>
      within(within(server).getByRole('radiogroup', { name: 'Policy for search' })).getByRole(
        'radio',
        { name: policy },
      );

    fireEvent.click(search(wiki, 'Deny'));
    fireEvent.click(search(other, 'Allow'));
    fireEvent.click(within(other).getByRole('button', { name: 'Save permissions' }));
    await screen.findByText(/^Permissions saved/);
    expect(search(other, 'Allow')).toBeChecked();
    expect(search(wiki, 'Deny')).toBeChecked();

    fireEvent.click(within(wiki).getByRole('button', { name: 'Save permissions' }));
    await waitFor(() =>
      expect(mockedUpdate).toHaveBeenLastCalledWith(
        'thread-1',
        expect.objectContaining({ connection_id: 3, tools: { search: 'deny' } }),
      ),
    );
  });

  it('resets explicit permissions to allow every tool without enabling a disabled server', async () => {
    mockedBindings.mockResolvedValue({
      bindings: [
        { ...binding, enabled: false, selection_pending: false, tools: { search: 'allow' } },
      ],
    });
    render(<McpSessionPanel threadId="thread-1" />);
    fireEvent.click(await screen.findByText('Tools and permissions'));
    fireEvent.click(screen.getByRole('button', { name: 'Reset to allow every tool' }));
    await waitFor(() =>
      expect(mockedUpdate).toHaveBeenCalledWith(
        'thread-1',
        expect.objectContaining({
          enabled: false,
          use_defaults: true,
          tools: {},
          resources: {},
          prompts: {},
        }),
      ),
    );
  });

  it('protects pending saves', async () => {
    const finish = held<{ bindings: McpBindingApi[] }>();
    mockedUpdate.mockReturnValue(finish.promise);
    render(<McpSessionPanel threadId="thread-1" />);
    press(await screen.findByRole('switch', { name: /Use Team wiki/ }));
    expectWaiting(screen.getByRole('switch'), mockedUpdate);
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(mockedBindings).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText('Tools and permissions'));
    const denied = screen.getAllByRole('radio', { name: 'Deny', hidden: true })[0];
    press(denied);
    expectWaiting(denied);
    expect(denied).not.toBeChecked();
    press(screen.getByRole('switch'));
    await finish.answer({ bindings: [{ ...binding, enabled: false }] });
    expect(screen.getByRole('switch')).not.toBeChecked();
    expect(screen.getByRole('switch')).toHaveFocus();
    expectReady(denied);
    fireEvent.click(denied);
    expect(denied).toBeChecked();
    expect(screen.getByRole('switch')).not.toHaveAttribute('aria-disabled');
  });

  it('keeps the saved switch state after a failed update', async () => {
    mockedUpdate.mockRejectedValue(new Error('Could not save'));
    render(<McpSessionPanel threadId="thread-1" />);
    fireEvent.click(await screen.findByRole('switch', { name: /Use Team wiki/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not save');
    expect(screen.getByRole('switch')).toBeChecked();
  });

  it('shows connected servers automatically, without an attach step or save, and an actionable connection error alongside them', async () => {
    mockedBindings.mockResolvedValue({ bindings: [binding, { ...unavailable, enabled: true }] });
    render(<McpSessionPanel threadId="thread-1" />);
    expect(await screen.findByText('Needs attention')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Manage connection' })).toHaveAttribute(
      'href',
      '/settings/plugins',
    );
    expect(screen.getByRole('switch', { name: /Use Team wiki/ })).toBeChecked();
    expect(screen.queryByRole('button', { name: /Attach/ })).not.toBeInTheDocument();
    expect(mockedUpdate).not.toHaveBeenCalled();
    expect(screen.getByText('Tools and permissions').closest('details')).not.toHaveAttribute(
      'open',
    );
  });

  it('counts one tool in the singular and more in the plural', async () => {
    const twoTools: McpBindingApi = {
      ...binding,
      connection_id: 5,
      connection_label: 'Issue tracker',
      capabilities: [...binding.capabilities, mcpCapability('tool', 'open')],
    };
    mockedBindings.mockResolvedValue({ bindings: [binding, twoTools] });
    render(<McpSessionPanel threadId="thread-1" />);
    expect(await screen.findByText('1 tool · Enabled')).toBeInTheDocument();
    expect(screen.getByText('2 tools · Enabled')).toBeInTheDocument();
  });

  it('is in Chinese for a reader of Chinese, but for what the servers say themselves', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const program: McpBindingApi = {
      ...binding,
      connection_id: 5,
      location: 'sandbox',
      capabilities: [mcpCapability('tool', 'open')],
    };
    mockedBindings.mockResolvedValue({
      bindings: [binding, { ...unavailable, error: null }, program],
    });
    const { container } = render(
      <LocaleProvider>
        <McpSessionPanel threadId="thread-1" />
      </LocaleProvider>,
    );
    expect(await screen.findAllByText('1 个工具 · 已启用')).toHaveLength(2);
    fireEvent.click(screen.getByText('工具与权限'));
    fireEvent.click(screen.getByRole('button', { name: '保存权限' }));
    expect(await screen.findByRole('status')).toHaveTextContent('权限已保存');

    // The names and descriptions that the servers gave.
    const theirs = /Team wiki|Old server|Search pages|search|summarize|page:\/\/\{slug\}|open/g;
    const names = [...container.querySelectorAll('[aria-label]')].map((part) =>
      part.getAttribute('aria-label'),
    );
    const words = [container.textContent, ...names].join(' ').replace(theirs, '');
    expect(words.match(/[A-Za-z]+/g)?.filter((word) => word !== 'MCP')).toEqual([]);
  });

  it('offers a direct setup link when there are no servers', async () => {
    mockedBindings.mockResolvedValue({ bindings: [] });
    render(<McpSessionPanel threadId="thread-1" />);
    expect(await screen.findByRole('link', { name: 'Add MCP server' })).toHaveAttribute(
      'href',
      '/settings/plugins',
    );
  });

  it('clears the previous conversation while the next conversation loads', async () => {
    const { rerender } = render(<McpSessionPanel threadId="thread-1" />);
    await screen.findByText('Team wiki');

    mockedBindings.mockImplementation(() => new Promise(() => {}));
    rerender(<McpSessionPanel threadId="thread-2" />);
    expect(screen.queryByText('Team wiki')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save permissions' })).not.toBeInTheDocument();
  });
});
