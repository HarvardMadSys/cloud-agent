'use client';

import { useCallback, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  getMcpConnectionCapabilities,
  listMcpConnections,
  type McpConnectionApi,
} from '@/lib/api/mcp';
import type { AgentConfigApi, McpBindingInputApi } from '@/lib/api/agents';
import { getErrorMessage } from '@/lib/utils/errors';
import type { Translator } from '@/lib/i18n/translate';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { mcpConnectionsKey } from './keptMcpConnections';

const NONE: McpConnectionApi[] = [];

/**
 * One of the owner's MCP servers, off for a new task until it is turned on here. Turning one on
 * names its tools explicitly: the control plane denies any capability a binding does not list, and
 * a binding with nothing allowed arrives switched off.
 */
export interface McpChoice {
  connection: Pick<McpConnectionApi, 'id' | 'label'>;
  selected: boolean;
  toolCount: number;
  busy: boolean;
  error?: string;
  /**
   * Cannot be selected until the connection is repaired. A failed attempt leaves the switch in
   * place: signing in elsewhere can make the next one work.
   */
  blocked: boolean;
}

/** A connection that cannot serve a task, and why, in the owner's terms. */
function unusable(connection: McpConnectionApi, t: Translator): string | null {
  if (connection.enabled === false) return t('attach.mcpDisabled');
  // A program cannot be tested from here: it starts with a chat, so a draft one can be turned on.
  if (connection.status === 'draft' && connection.location !== 'sandbox') {
    return t('attach.mcpDraft');
  }
  if (connection.status === 'error' || connection.error_kind !== 'none') {
    return connection.error_kind === 'needs_authorization'
      ? t('attach.mcpNeedsSignIn')
      : t('attach.mcpUnavailable');
  }
  return null;
}

/** Undefined until /config answers: nothing says yet that the runtime cannot take them. */
export function mcpBlockedReason(
  config: Pick<AgentConfigApi, 'mcp_runtimes'> | null,
  runtime: string,
  t: Translator,
): string | undefined {
  return config && !config.mcp_runtimes.includes(runtime)
    ? t('attach.mcpUnsupported', { runtime })
    : undefined;
}

/**
 * The servers a new task can be given. It shows the account's last answer and reads again behind
 * it. A choice whose connection the new answer no longer has is not sent.
 */
export function useComposerMcp(t: Translator, account: string | undefined) {
  const { data, error, isPending, isFetching, refetch } = useQuery(
    { queryKey: mcpConnectionsKey(account), queryFn: listMcpConnections, gcTime: Infinity },
    appQueryClient,
  );
  const connections = data?.connections ?? NONE;
  const loading = isPending || (error !== null && isFetching);
  const [chosen, setChosen] = useState<Map<number, McpBindingInputApi>>(new Map());
  const [busy, setBusy] = useState<Set<number>>(new Set());
  const [failures, setFailures] = useState<Map<number, string>>(new Map());

  const reload = useCallback(async () => {
    await refetch();
  }, [refetch]);

  const toggle = useCallback(
    async (connection: McpChoice['connection'], on: boolean) => {
      const id = connection.id;
      if (!on) {
        setChosen((old) => {
          const next = new Map(old);
          next.delete(id);
          return next;
        });
        return;
      }
      setBusy((old) => new Set(old).add(id));
      setFailures((old) => {
        const next = new Map(old);
        next.delete(id);
        return next;
      });
      try {
        const capabilities = await getMcpConnectionCapabilities(id);
        const tools = Object.fromEntries(
          capabilities
            .filter((capability) => capability.kind === 'tool')
            .map((capability) => [capability.name, 'allow' as const]),
        );
        let binding: McpBindingInputApi = { connection_id: id, tools, enabled: true };
        if (Object.keys(tools).length === 0) {
          // A program lists its tools only once a chat has started it, so it is turned on with
          // every tool allowed. A service lists them when tested; binding one with nothing to call
          // would arrive switched off.
          const program = connections.find((row) => row.id === id)?.location === 'sandbox';
          if (!program) throw new Error(t('attach.mcpNoTools'));
          binding = { connection_id: id, tools: {}, enabled: true, use_defaults: true };
        }
        setChosen((old) => new Map(old).set(id, binding));
      } catch (cause) {
        setFailures((old) => new Map(old).set(id, getErrorMessage(cause)));
      } finally {
        setBusy((old) => {
          const next = new Set(old);
          next.delete(id);
          return next;
        });
      }
    },
    [connections, t],
  );

  const clear = useCallback(() => setChosen(new Map()), []);

  const choices: McpChoice[] = connections.map((connection) => {
    const structural = unusable(connection, t);
    return {
      connection,
      selected: chosen.has(connection.id),
      toolCount:
        Object.keys(chosen.get(connection.id)?.tools ?? {}).length || connection.tool_count,
      busy: busy.has(connection.id),
      error: failures.get(connection.id) ?? structural ?? undefined,
      blocked: structural !== null,
    };
  });

  const bindings = [...chosen.values()].filter((binding) =>
    connections.some((connection) => connection.id === binding.connection_id),
  );

  return {
    choices,
    loading,
    error: error && !loading ? getErrorMessage(error) : null,
    reload,
    toggle,
    clear,
    count: bindings.length,
    /** What the create request sends. Empty means the task gets no servers. */
    bindings,
  };
}
