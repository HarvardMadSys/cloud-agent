// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { McpConnectionApi } from '@/lib/api/mcp';
import { getMcpConnectionCapabilities, listMcpConnections } from '@/lib/api/mcp';
import { translate, type Translator } from '@/lib/i18n/translate';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { deferred } from '@/test/deferred';
import { keepMcpConnections } from './keptMcpConnections';
import { mcpBlockedReason, useComposerMcp } from './useComposerMcp';

vi.mock('@/lib/api/mcp', async (original) => ({
  ...(await original<typeof import('@/lib/api/mcp')>()),
  listMcpConnections: vi.fn(),
  getMcpConnectionCapabilities: vi.fn(),
}));

const t = ((key: string) => key) as Parameters<typeof useComposerMcp>[0];

function connection(fields: Partial<McpConnectionApi>): McpConnectionApi {
  return {
    id: 1,
    label: 'Docs',
    template: null,
    transport: 'streamable-http',
    location: 'remote',
    url: 'https://docs.example.com/mcp',
    argv: [],
    auth_kind: 'none',
    status: 'draft',
    error_kind: 'none',
    error_detail: null,
    account_label: null,
    has_credential: false,
    secret_hint: null,
    config_revision: 1,
    server_name: null,
    server_version: null,
    protocol_version: null,
    tool_count: 0,
    resource_count: 0,
    prompt_count: 0,
    ...fields,
  } as McpConnectionApi;
}

const program = connection({
  id: 2,
  label: 'Playwright',
  transport: 'stdio',
  location: 'sandbox',
  url: null,
  argv: ['npx', '-y', '@playwright/mcp@0.0.83'],
});

function listing(connections: McpConnectionApi[]) {
  return { connections, templates: [] } as unknown as Awaited<
    ReturnType<typeof listMcpConnections>
  >;
}

describe('useComposerMcp', () => {
  it('lets a chat turn on a program nobody could test, and still holds back an untested service', async () => {
    vi.mocked(listMcpConnections).mockResolvedValue({
      connections: [connection({ id: 1, label: 'Service' }), program],
      templates: [],
    } as Awaited<ReturnType<typeof listMcpConnections>>);

    const { result } = renderHook(() => useComposerMcp(t, 'alice'));
    await waitFor(() => expect(result.current.loading).toBe(false));

    const byLabel = Object.fromEntries(
      result.current.choices.map((choice) => [choice.connection.label, choice]),
    );
    expect(byLabel.Service).toMatchObject({ blocked: true, error: 'attach.mcpDraft' });
    expect(byLabel.Playwright.blocked).toBe(false);
    expect(byLabel.Playwright.error).toBeUndefined();
  });

  it('turns on a program that has not listed its tools yet, every tool asking first', async () => {
    vi.mocked(listMcpConnections).mockResolvedValue(listing([program]));
    vi.mocked(getMcpConnectionCapabilities).mockResolvedValue([]);

    const { result } = renderHook(() => useComposerMcp(t, 'alice'));
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(() => result.current.toggle(program, true));

    expect(result.current.choices[0]).toMatchObject({ selected: true, error: undefined });
    expect(result.current.bindings).toEqual([
      { connection_id: 2, tools: {}, enabled: true, use_defaults: true },
    ]);
  });

  it('still asks for a test before turning on a service that lists no tools', async () => {
    const service = connection({ id: 1, label: 'Service', status: 'active' });
    vi.mocked(listMcpConnections).mockResolvedValue(listing([service]));
    vi.mocked(getMcpConnectionCapabilities).mockResolvedValue([]);

    const { result } = renderHook(() => useComposerMcp(t, 'alice'));
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(() => result.current.toggle(service, true));

    expect(result.current.choices[0]).toMatchObject({
      selected: false,
      error: 'attach.mcpNoTools',
    });
    expect(result.current.bindings).toEqual([]);
  });
});

describe("the account's last answer", () => {
  const service = connection({ id: 1, label: 'Service', status: 'active' });

  async function open() {
    const view = renderHook(() => useComposerMcp(t, 'alice'));
    await waitFor(() => expect(view.result.current.loading).toBe(false));
    return view;
  }

  it('is offered at once, and one chosen that the next answer has lost is not sent', async () => {
    vi.mocked(listMcpConnections).mockResolvedValue(listing([service, program]));
    vi.mocked(getMcpConnectionCapabilities).mockResolvedValue([]);
    (await open()).unmount();

    const now = deferred<Awaited<ReturnType<typeof listMcpConnections>>>();
    vi.mocked(listMcpConnections).mockReturnValue(now.promise);
    const { result } = renderHook(() => useComposerMcp(t, 'alice'));
    expect(result.current.loading).toBe(false);
    expect(result.current.choices).toHaveLength(2);
    await act(() => result.current.toggle(program, true));
    expect(result.current.count).toBe(1);

    await act(async () => now.resolve(listing([service])));
    await waitFor(() => expect(result.current.choices).toHaveLength(1));
    expect(result.current.count).toBe(0);
    expect(result.current.bindings).toEqual([]);
  });

  it('is what Settings read last, whatever an earlier read answers later', async () => {
    const early = deferred<Awaited<ReturnType<typeof listMcpConnections>>>();
    vi.mocked(listMcpConnections).mockReturnValue(early.promise);
    renderHook(() => useComposerMcp(t, 'alice')).unmount();
    keepMcpConnections('alice', listing([program]));
    await act(async () => early.resolve(listing([service])));

    vi.mocked(listMcpConnections).mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => useComposerMcp(t, 'alice'));
    expect(result.current.choices.map((choice) => choice.connection.label)).toEqual(['Playwright']);
  });

  it('is not shown to another account, nor after the session has ended', async () => {
    vi.mocked(listMcpConnections).mockResolvedValue(listing([service]));
    (await open()).unmount();
    vi.mocked(listMcpConnections).mockReturnValue(new Promise(() => {}));
    expect(renderHook(() => useComposerMcp(t, 'bob')).result.current.choices).toEqual([]);
    clearAccountResources();
    expect(renderHook(() => useComposerMcp(t, 'alice')).result.current.choices).toEqual([]);
  });

  it('gives way to the error of a failed read, which a retry clears', async () => {
    vi.mocked(listMcpConnections).mockRejectedValueOnce(new Error('down'));
    const { result } = renderHook(() => useComposerMcp(t, 'alice'));
    await waitFor(() => expect(result.current.error).toBe('down'));
    vi.mocked(listMcpConnections).mockResolvedValue(listing([service]));
    await act(() => result.current.reload());
    await waitFor(() => expect(result.current.choices).toHaveLength(1));
    expect(result.current.error).toBeNull();
  });
});

describe('mcpBlockedReason', () => {
  const english: Translator = (key, vars) => translate('en', key, vars);

  it('says nothing until the configuration has answered', () => {
    expect(mcpBlockedReason(null, 'pi', english)).toBeUndefined();
  });

  it('says nothing for a runtime that can be given MCP servers', () => {
    expect(
      mcpBlockedReason({ mcp_runtimes: ['claude-code', 'pi'] }, 'pi', english),
    ).toBeUndefined();
  });

  it('names a runtime that cannot', () => {
    expect(mcpBlockedReason({ mcp_runtimes: ['claude-code'] }, 'pi', english)).toBe(
      'pi cannot be given MCP connections',
    );
  });
});
