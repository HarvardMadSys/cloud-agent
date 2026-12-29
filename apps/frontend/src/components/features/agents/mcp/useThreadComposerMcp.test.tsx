// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getMcpThreadBindings, updateMcpThreadBinding, type McpBindingApi } from '@/lib/api/mcp';
import { useThreadComposerMcp } from './useThreadComposerMcp';
import { McpSubmenu } from './McpSubmenu';
import { held } from '@/test/heldRequest';
import { mcpBinding } from '@/test/mcp';

vi.mock('@/lib/api/mcp', () => ({
  getMcpThreadBindings: vi.fn(),
  updateMcpThreadBinding: vi.fn(),
}));

function binding(overrides: Partial<McpBindingApi> = {}): McpBindingApi {
  return mcpBinding({ enabled: false, tools: { search: 'deny' }, ...overrides });
}

beforeEach(() => vi.resetAllMocks());
afterEach(cleanup);

function ThreadMenu() {
  const mcp = useThreadComposerMcp('thread');
  return (
    <McpSubmenu
      choices={mcp.choices}
      loading={mcp.loading}
      error={mcp.error}
      onRetry={mcp.reload}
      onToggle={(choice, on) => void mcp.toggle(choice.connection, on)}
    />
  );
}

it.each([true, false])(
  'keeps off/on reversible and preserves permissions when available=%s',
  async (available) => {
    const saved = binding({
      enabled: true,
      available,
      error: available ? null : 'This connection is turned off.',
      tools: { search: 'allow', delete: 'deny' },
      resources: { 'notes://index': 'confirm' },
      prompts: { summarize: 'confirm' },
    });
    vi.mocked(getMcpThreadBindings).mockResolvedValue({ bindings: [saved] });
    vi.mocked(updateMcpThreadBinding).mockImplementation(async (_threadId, request) => ({
      bindings: [{ ...saved, enabled: request.enabled }],
    }));
    render(<ThreadMenu />);
    const toggle = await screen.findByRole('switch', { name: 'Notes' });
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => {
      expect(screen.getByRole('switch', { name: 'Notes' })).not.toBeChecked();
      expect(screen.getByRole('switch', { name: 'Notes' })).toBeEnabled();
    });
    fireEvent.click(screen.getByRole('switch', { name: 'Notes' }));
    await waitFor(() => expect(screen.getByRole('switch', { name: 'Notes' })).toBeChecked());
    expect(updateMcpThreadBinding).toHaveBeenLastCalledWith('thread', {
      connection_id: 7,
      alias: 'notes',
      enabled: true,
      use_defaults: false,
      tools: saved.tools,
      resources: saved.resources,
      prompts: saved.prompts,
    });
    if (!available) {
      expect(screen.getByText('This connection is turned off.')).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'Manage connection' })).toHaveAttribute(
        'href',
        '/settings/plugins',
      );
    }
  },
);

it('offers connection recovery after reopening an unavailable, disabled conversation choice', async () => {
  vi.mocked(getMcpThreadBindings).mockResolvedValue({
    bindings: [binding({ available: false, error: 'This connection is turned off.' })],
  });
  render(<ThreadMenu />);
  expect(await screen.findByRole('switch', { name: 'Notes' })).toBeEnabled();
  expect(screen.getByRole('switch', { name: 'Notes' })).not.toBeChecked();
  expect(screen.getByRole('link', { name: 'Manage connection' })).toHaveAttribute(
    'href',
    '/settings/plugins',
  );
});

it('offers recovery for an unavailable new-task choice without allowing selection', () => {
  const onToggle = vi.fn();
  render(
    <McpSubmenu
      choices={[
        {
          connection: { id: 7, label: 'Notes' },
          selected: false,
          toolCount: 0,
          busy: false,
          blocked: true,
          error: 'turned off',
        },
      ]}
      loading={false}
      error={null}
      onRetry={vi.fn()}
      onToggle={onToggle}
    />,
  );
  expect(screen.queryByRole('switch', { name: 'Notes' })).not.toBeInTheDocument();
  expect(onToggle).not.toHaveBeenCalled();
  expect(screen.getByRole('link', { name: 'Manage connection' })).toHaveAttribute(
    'href',
    '/settings/plugins',
  );
});

const RULES = { tools: { search: 'deny', fetch: 'allow' }, resources: {}, prompts: {} } as const;

it.each([
  ['a denial and an allowed tool', RULES],
  ['only denials', { ...RULES, tools: { search: 'deny', fetch: 'deny' } }],
  ['every tool but a denied one', { ...RULES, selection_pending: true }],
  ['only a denied prompt', { tools: {}, resources: {}, prompts: { summarize: 'deny' } }],
  ['a program with rules', { ...RULES, location: 'sandbox' }],
] as Array<[string, Partial<McpBindingApi>]>)(
  'changes no permission when it switches a server with %s off and on',
  async (_name, chosen) => {
    const saved = binding({ enabled: true, ...chosen });
    vi.mocked(getMcpThreadBindings).mockResolvedValue({ bindings: [saved] });
    vi.mocked(updateMcpThreadBinding).mockImplementation(async (_threadId, request) => ({
      bindings: [{ ...saved, enabled: request.enabled }],
    }));
    const { result } = renderHook(() => useThreadComposerMcp('thread'));
    await waitFor(() => expect(result.current.count).toBe(1));
    for (const enabled of [false, true]) {
      await act(async () => result.current.toggle(result.current.choices[0]!.connection, enabled));
      expect(updateMcpThreadBinding).toHaveBeenLastCalledWith('thread', {
        connection_id: 7,
        alias: 'notes',
        enabled,
        use_defaults: saved.selection_pending,
        tools: saved.tools,
        resources: saved.resources,
        prompts: saved.prompts,
      });
    }
  },
);

it('enables a server without any rule with every tool allowed', async () => {
  vi.mocked(getMcpThreadBindings).mockResolvedValue({ bindings: [binding({ tools: {} })] });
  vi.mocked(updateMcpThreadBinding).mockResolvedValue({
    bindings: [binding({ enabled: true, selection_pending: true, tools: {} })],
  });
  const { result } = renderHook(() => useThreadComposerMcp('thread'));
  await waitFor(() => expect(result.current.choices).toHaveLength(1));
  await act(async () => result.current.toggle(result.current.choices[0]!.connection, true));
  expect(updateMcpThreadBinding).toHaveBeenCalledWith('thread', {
    connection_id: 7,
    alias: 'notes',
    enabled: true,
    use_defaults: true,
    tools: {},
    resources: {},
    prompts: {},
  });
  expect(result.current.count).toBe(1);
});

it('keeps the saved selection after a failed update and lets the user retry', async () => {
  vi.mocked(getMcpThreadBindings).mockResolvedValue({
    bindings: [binding({ enabled: true, selection_pending: true })],
  });
  vi.mocked(updateMcpThreadBinding)
    .mockRejectedValueOnce(new Error('Save failed'))
    .mockResolvedValueOnce({ bindings: [binding()] });
  const { result } = renderHook(() => useThreadComposerMcp('thread'));
  await waitFor(() => expect(result.current.count).toBe(1));
  await act(async () => result.current.toggle(result.current.choices[0]!.connection, false));
  expect(result.current.error).toBe('Save failed');
  expect(result.current.count).toBe(1);
  expect(result.current.saving).toBe(false);
  await act(async () => result.current.toggle(result.current.choices[0]!.connection, false));
  expect(result.current.error).toBeNull();
  expect(result.current.count).toBe(0);
});

it('ignores an old conversation update after switching threads', async () => {
  vi.mocked(getMcpThreadBindings)
    .mockResolvedValueOnce({ bindings: [binding()] })
    .mockResolvedValueOnce({ bindings: [] });
  const finish = held<{ bindings: McpBindingApi[] }>();
  vi.mocked(updateMcpThreadBinding).mockReturnValue(finish.promise);
  const { result, rerender } = renderHook(({ threadId }) => useThreadComposerMcp(threadId), {
    initialProps: { threadId: 'old-thread' },
  });
  await waitFor(() => expect(result.current.choices).toHaveLength(1));
  act(() => {
    void result.current.toggle(result.current.choices[0]!.connection, true);
  });
  rerender({ threadId: 'new-thread' });
  await waitFor(() => expect(result.current.loading).toBe(false));
  await finish.answer({ bindings: [binding({ enabled: true })] });
  expect(result.current.choices).toEqual([]);
  expect(result.current.saving).toBe(false);
});

it.each([
  ['was long ago', false],
  ['failed', true],
])('turns a server off with the permissions it has now when the last read %s', async (_, fails) => {
  const before = binding({ enabled: true, tools: { search: 'allow' } });
  const now = binding({ enabled: true, tools: { search: 'deny' } });
  vi.mocked(getMcpThreadBindings).mockResolvedValueOnce({ bindings: [before] });
  vi.mocked(updateMcpThreadBinding).mockResolvedValue({ bindings: [{ ...now, enabled: false }] });
  const { result } = renderHook(() => useThreadComposerMcp('thread'));
  await waitFor(() => expect(result.current.count).toBe(1));
  if (fails) {
    vi.mocked(getMcpThreadBindings).mockRejectedValueOnce(new Error('Away.'));
    await act(async () => void result.current.reload());
    expect(result.current.error).toBe('Away.');
  }

  // The chip of a server stays, and its button turns the server off.
  vi.mocked(getMcpThreadBindings).mockResolvedValue({ bindings: [now] });
  await act(async () => result.current.toggle(result.current.choices[0]!.connection, false));
  expect(updateMcpThreadBinding).toHaveBeenCalledExactlyOnceWith(
    'thread',
    expect.objectContaining({ enabled: false, tools: { search: 'deny' } }),
  );
  expect(result.current.error).toBeNull();
});
