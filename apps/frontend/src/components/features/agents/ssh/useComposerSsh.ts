'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useRead } from '@/components/providers/useRead';
import {
  getSshThreadBindings,
  replaceSshThreadBindings,
  type SshBindingApi,
  type SshServerApi,
} from '@/lib/api/sshServers';
import { getErrorMessage } from '@/lib/utils/errors';
import { sshServers } from '../composerReads';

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
  toggle: (id: string, on: boolean) => void;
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
 * the account got, here or in Settings, shows until the new one arrives, and stays if that fails.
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

/** An existing chat: each switch replaces its selection on the server, effective at once. */
export function useThreadComposerSsh(threadId?: string): ComposerSsh {
  const {
    servers,
    loading: serversLoading,
    error: serversError,
    reload: reloadServers,
  } = useServers();
  /** Null until they are read: no switch is shown before it is known. */
  const [bindings, setBindings] = useState<SshBindingApi[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const generation = useRef(0);
  const operation = useRef(false);

  const reloadBindings = useCallback(async () => {
    if (!threadId || operation.current) return;
    const request = ++generation.current;
    setLoading(true);
    setError(null);
    try {
      const found = await getSshThreadBindings(threadId);
      if (request === generation.current) setBindings(found);
    } catch (cause) {
      if (request === generation.current) setError(getErrorMessage(cause));
    } finally {
      if (request === generation.current) setLoading(false);
    }
  }, [threadId]);

  // A different chat starts empty; its selection is read when the menu opens.
  useEffect(() => {
    setBindings(null);
    setSaving(false);
    setError(null);
    operation.current = false;
    return () => {
      generation.current += 1;
    };
  }, [threadId]);

  const enabled = new Set(bindings?.filter((b) => b.enabled).map((b) => b.server_id));

  const toggle = useCallback(
    async (id: string, on: boolean) => {
      if (!threadId || !bindings || operation.current) return;
      operation.current = true;
      const request = ++generation.current;
      const next = new Set(bindings.filter((b) => b.enabled).map((b) => b.server_id));
      if (on) next.add(id);
      else next.delete(id);
      setLoading(false);
      setSaving(true);
      setError(null);
      try {
        const result = await replaceSshThreadBindings(threadId, [...next]);
        if (request === generation.current) setBindings(result);
      } catch (cause) {
        if (request === generation.current) setError(getErrorMessage(cause));
      } finally {
        if (request === generation.current) {
          operation.current = false;
          setSaving(false);
        }
      }
    },
    [bindings, threadId],
  );

  function asChoice(server: SshServerApi) {
    const selected = enabled.has(server.id);
    // A server that is on can always be turned off.
    return toChoice(server, selected, server.status !== 'ready' && !selected);
  }

  return {
    choices: bindings ? servers.map(asChoice) : [],
    loading: serversLoading || loading,
    saving,
    error: error ?? serversError,
    count: enabled.size,
    reload: () => {
      reloadServers();
      void reloadBindings();
    },
    toggle: (id, on) => void toggle(id, on),
  };
}
