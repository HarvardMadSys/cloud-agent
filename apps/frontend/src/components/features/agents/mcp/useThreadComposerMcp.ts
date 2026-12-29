'use client';

import { useEffect, useState } from 'react';
import { getMcpThreadBindings, updateMcpThreadBinding } from '@/lib/api/mcp';
import { keptRead } from '@/lib/query/keptRead';
import { bindingRequest, switched } from './bindingChanges';
import { onceRested } from '../taskOpening';
import { useChatChoices } from '../useChatChoices';
import type { McpChoice } from './useComposerMcp';

const chatBindings = keptRead(
  'mcp-chat-bindings',
  (_signal, threadId: string) => getMcpThreadBindings(threadId),
  { most: 0 },
);

/** An existing conversation's effective bindings, including account defaults. */
export function useThreadComposerMcp(threadId?: string) {
  const [rested, setRested] = useState(false);
  useEffect(() => onceRested(() => setRested(true)), []);
  const { data, loading, saving, error, reload, change } = useChatChoices(chatBindings, threadId, {
    atOnce: rested,
  });
  const bindings = data?.bindings ?? [];

  async function toggle(
    connection: McpChoice['connection'],
    enabled: boolean,
    onError?: (error: string | null) => void,
  ) {
    await change(async (id, now) => {
      const binding = now.bindings.find((row) => row.connection_id === connection.id);
      if (!binding) return now;
      return updateMcpThreadBinding(id, bindingRequest(switched(binding, enabled)));
    }, onError);
  }

  const choices: McpChoice[] = bindings.map((binding) => ({
    connection: { id: binding.connection_id, label: binding.connection_label },
    selected: binding.enabled,
    toolCount: binding.capabilities.filter((capability) => capability.kind === 'tool').length,
    busy: saving,
    error: binding.error ?? undefined,
    // Availability belongs to the account connection: keep the switch reversible even while the
    // connection is off.
    blocked: false,
  }));
  return {
    choices,
    loading,
    saving,
    error,
    reload,
    toggle,
    count: bindings.filter((binding) => binding.enabled).length,
  };
}
