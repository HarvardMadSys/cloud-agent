'use client';

import { useCallback, useState } from 'react';
import { useRead } from '@/components/providers/useRead';
import {
  getSshThreadBindings,
  replaceSshThreadBindings,
  type SshBindingApi,
  type SshServerApi,
} from '@/lib/api/sshServers';
import { keptRead } from '@/lib/query/keptRead';
import { getErrorMessage } from '@/lib/utils/errors';
import { sshServers } from '../composerReads';
import { useChatChoices } from '../useChatChoices';

/**
 * One server in the composer's SSH list. Only one whose check passed can be turned on: until then
 * nothing has confirmed its host key or that the platform's key logs in.
 */
export interface SshChoice {
  id: string;
  name: string;
  /** `user@address:port`, as the agent will log in. */
  login: string;
  selected: boolean;
  /** Never checked, or its check failed: shown without a switch. */
  blocked: boolean;
  /**
   * Cleared once a check passes or the address changes, so a blocked server without it has not
   * been checked since.
   */
  checkFailed: boolean;
}

export interface ComposerSsh {
  choices: SshChoice[];
  loading: boolean;
  saving: boolean;
  error: string | null;
  count: number;
  reload: () => void;
  /** `onError` hears why a chat's server stayed as it was; in the menu, `error` says it. */
  toggle: (id: string, on: boolean, onError?: (error: string | null) => void) => void;
}

function toChoice(server: SshServerApi, selected: boolean, blocked: boolean): SshChoice {
  return {
    id: server.id,
    name: server.name,
    login: `${server.username}@${server.pinned_address ?? server.address}:${server.port}`,
    selected,
    blocked,
    checkFailed: Boolean(server.last_check_error),
  };
}

const NONE: SshServerApi[] = [];

/**
 * Read when the composer's menu asks for them: most chats never open the SSH list. The last list
 * the account got, here or in Settings, shows until the new one arrives.
 */
function useServers() {
  const [asked, setAsked] = useState(false);
  const read = useRead(sshServers, [], { active: asked });
  return {
    servers: read.data?.servers ?? NONE,
    /** Nothing to show yet, or a failed read is tried again. */
    loading: asked && (read.loading || (read.refreshing && read.error !== null)),
    error: read.error === null ? null : getErrorMessage(read.error),
    reload: () => {
      if (asked) void read.refresh();
      else setAsked(true);
    },
  };
}

/** A new task: the selection is local until the create request carries it. */
export function useComposerSsh(): ComposerSsh & { serverIds: string[] } {
  const { servers, loading, error, reload } = useServers();
  const [chosen, setChosen] = useState<Set<string>>(new Set());

  const toggle = useCallback((id: string, on: boolean) => {
    setChosen((old) => {
      const next = new Set(old);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);

  const ready = new Set(servers.filter((s) => s.status === 'ready').map((s) => s.id));
  const serverIds = [...chosen].filter((id) => ready.has(id));

  return {
    choices: servers.map((server) =>
      toChoice(server, chosen.has(server.id), server.status !== 'ready'),
    ),
    loading,
    saving: false,
    error,
    count: serverIds.length,
    reload,
    toggle,
    /** What the create request sends. Empty means the chat reaches no server. */
    serverIds,
  };
}

const chatBindings = keptRead(
  'ssh-chat-bindings',
  (_signal, threadId: string) => getSshThreadBindings(threadId),
  { most: 0 },
);

const turnedOn = (bindings: SshBindingApi[] | null) =>
  new Set(bindings?.filter((b) => b.enabled).map((b) => b.server_id));

/** An existing chat: each switch replaces its selection on the server, effective at once. */
export function useThreadComposerSsh(threadId?: string): ComposerSsh {
  const account = useServers();
  // Read when the menu opens, with the servers.
  const chat = useChatChoices(chatBindings, threadId, { atOnce: false });
  const enabled = turnedOn(chat.data);

  function toggle(id: string, on: boolean, onError?: (error: string | null) => void) {
    void chat.change((thread, now) => {
      const next = turnedOn(now);
      if (on) next.add(id);
      else next.delete(id);
      return replaceSshThreadBindings(thread, [...next]);
    }, onError);
  }

  function asChoice(server: SshServerApi) {
    const selected = enabled.has(server.id);
    // A server that is on can always be turned off.
    return toChoice(server, selected, server.status !== 'ready' && !selected);
  }

  return {
    choices: chat.data ? account.servers.map(asChoice) : [],
    loading: account.loading || chat.loading,
    saving: chat.saving,
    error: chat.error ?? account.error,
    count: enabled.size,
    reload: () => {
      account.reload();
      chat.reload();
    },
    toggle,
  };
}
