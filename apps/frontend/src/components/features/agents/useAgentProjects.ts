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
 * The caller's projects, for the sidebar's folder tree. A read the server did not answer shows no
 * error; it is read again when the server answers (`serverReach.ts`).
 */
export function useAgentProjects(
  archived = false,
  enabled = true,
  read = listAgentProjects,
): {
  projects: SidebarProject[];
  loading: boolean;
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
    const request = new AbortController();
    const requestGeneration = generation.current;
    const current = () => !request.signal.aborted && requestGeneration === generation.current;
    if (!enabled) return;
    unanswered.current = false;
    read(archived, request.signal)
      .then((api) => {
        if (!current()) return;
        setProjects(
          api.map((project) => ({
            ...project,
            repo: projectKey(project.repo, project.project_id),
          })),
        );
        setError(null);
        setLoading(false);
        readAnswered();
      })
      .catch((cause: unknown) => {
        if (!current()) return;
        unanswered.current = readFailed(cause);
        if (unanswered.current) return;
        setError(failure(cause, 'sidebar.projectsFailed'));
        setLoading(false);
      });
    return () => request.abort();
  }, [archived, tick, enabled, read]);

  return { projects, loading, error, reload };
}
