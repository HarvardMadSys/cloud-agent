'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';

import { validateComputeConnection, type ComputeConnection } from '@/lib/api/compute';
import type { KeptRead } from '@/lib/query/keptRead';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAdminView } from '../../adminKept';
import type { SavedConnections, ServerChoices } from '../../reads/connections';
import { accessDenied } from '../../shared';
import { useAdminRead } from '../../useAdminRead';

/** The saved accounts and keys, as `kept` reads them, and the checks that are out. */
export function useConnections<Answer extends ServerChoices>(kept: KeptRead<Answer, []>) {
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const view = useAdminView(kept);
  const { data, replace, retry, ...read } = useAdminRead(view, 0, onDenied);
  const latest = useRef(data);
  useEffect(() => {
    latest.current = data;
  }, [data]);
  const mounted = useMountedRef();
  const [checking, setChecking] = useState<ReadonlySet<string>>(new Set());
  /** Why the last check of one failed, by its ID. */
  const [refusals, setRefusals] = useState<Record<string, string>>({});

  const put = (connection: ComputeConnection) => {
    if (!mounted.current || !latest.current) return;
    const { connections } = latest.current;
    latest.current = {
      ...latest.current,
      connections: connections.some(({ id }) => id === connection.id)
        ? connections.map((item) => (item.id === connection.id ? connection : item))
        : [...connections, connection],
    };
    replace(latest.current);
  };

  const check = async ({ id, name }: ComputeConnection) => {
    setRefusals(({ [id]: _, ...others }) => others);
    setChecking((ids) => new Set(ids).add(id));
    try {
      put((await validateComputeConnection(id)).connection);
      toast.success(`${name} works`);
    } catch (cause) {
      if (mounted.current) setRefusals((all) => ({ ...all, [id]: getErrorMessage(cause) }));
    } finally {
      if (mounted.current) {
        setChecking((ids) => new Set([...ids].filter((other) => other !== id)));
        // What the check left on its record, and what uses it.
        retry();
      }
    }
  };

  /** Shows what a read answers, and fails with why it does not. */
  const show = useCallback(
    async (answer: Promise<Answer>) => {
      try {
        const next = await answer;
        replace(next);
        return next;
      } catch (cause) {
        if (accessDenied(cause)) setDenied(true);
        throw cause;
      }
    },
    [replace],
  );
  const poll = useCallback(() => show(view.read()), [show, view]);
  const reread = useCallback(() => show(view.reread()), [show, view]);

  // One function for good, for the rows, which are drawn again when it changes.
  const send = useRef(check);
  useEffect(() => {
    send.current = check;
  });
  const checkRow = useCallback(
    (connection: ComputeConnection) => void send.current(connection),
    [],
  );

  return {
    ...read,
    data,
    retry,
    poll,
    /** The same, and not what a read under way may have from before. */
    reread,
    denied,
    /** A credential can be kept. Without it nothing is added, edited or checked. */
    usable: data?.catalog.secret_store_configured === true,
    checking,
    refusals,
    check: checkRow,
    /** Added or edited. It is checked at once, so that why it does not work shows here. */
    saved: (connection: ComputeConnection) => {
      put(connection);
      void check(connection);
    },
    removed: (connection: ComputeConnection) => {
      toast.success(`${connection.name} removed`);
      if (latest.current)
        replace({
          ...latest.current,
          connections: latest.current.connections.filter(({ id }) => id !== connection.id),
        });
    },
  };
}

export type Connections = ReturnType<typeof useConnections<SavedConnections>>;
