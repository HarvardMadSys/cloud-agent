'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { listAgentProjects, type AgentProjectApi } from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { onRetryReads, readAnswered, readFailed } from '@/lib/api/serverReach';
import { failure, type Message } from '@/lib/i18n/translate';
import { projectKey } from '@/lib/temporaryWorkspace';

/** A project as the sidebar keys it: a repository, or `TEMPORARY_WORKSPACE`. */
export type SidebarProject = Omit<AgentProjectApi, 'repo'> & { repo: string };

/**
 * The caller's projects, for the sidebar's folder tree.
 *
 * A read the server did not answer shows no error: the projects read last
 * stay, or the list is still loading, until a read is answered
 * (`serverReach.ts`).
 */
export function useAgentProjects(
  archived = false,
  enabled = true,
): {
  projects: SidebarProject[];
  loading: boolean;
  /** Why the last read failed, said in the reader's language where it is shown. */
  error: Message | null;
  reload: () => void;
} {
  const [projects, setProjects] = useState<SidebarProject[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<Message | null>(null);
  const [tick, setTick] = useState(0);
  const generation = useRef(0);
  const unanswered = useRef(false);

  const reload = useCallback(() => {
    generation.current += 1;
    setTick((value) => value + 1);
  }, []);

  useEffect(() => onAgentSessionsChanged(reload), [reload]);
  useEffect(
    () =>
      onRetryReads(() => {
        if (unanswered.current) reload();
      }),
    [reload],
  );

  useEffect(() => {
    let cancelled = false;
    const requestGeneration = generation.current;
    const current = () => !cancelled && requestGeneration === generation.current;
    if (!enabled) return;
    unanswered.current = false;
    listAgentProjects(archived)
      .then((api) => {
        if (!current()) return;
        setProjects(api.map((project) => ({ ...project, repo: projectKey(project.repo) })));
        setError(null);
        setLoading(false);
        readAnswered();
      })
      .catch((cause: unknown) => {
        if (!current()) return;
        // Still loading, as far as the list can say, until a read is answered.
        unanswered.current = readFailed(cause);
        if (unanswered.current) return;
        setError(failure(cause, 'sidebar.projectsFailed'));
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [archived, tick, enabled]);

  return { projects, loading, error, reload };
}
