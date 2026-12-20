'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { listAgentProjects, type AgentProjectApi } from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { projectKey } from '@/lib/temporaryWorkspace';
import { failureText } from '@/lib/utils/errors';

/** A project as the sidebar keys it: a repository, or `TEMPORARY_WORKSPACE`. */
export type SidebarProject = Omit<AgentProjectApi, 'repo'> & { repo: string };

/** The caller's projects, for the sidebar's folder tree. */
export function useAgentProjects(
  archived = false,
  enabled = true,
): {
  projects: SidebarProject[];
  loading: boolean;
  error: string | null;
  reload: () => void;
} {
  const [projects, setProjects] = useState<SidebarProject[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const generation = useRef(0);

  const reload = useCallback(() => {
    generation.current += 1;
    setTick((value) => value + 1);
  }, []);

  useEffect(() => onAgentSessionsChanged(reload), [reload]);

  useEffect(() => {
    let cancelled = false;
    const requestGeneration = generation.current;
    if (!enabled) return;
    listAgentProjects(archived)
      .then((api) => {
        if (cancelled || requestGeneration !== generation.current) return;
        setProjects(api.map((project) => ({ ...project, repo: projectKey(project.repo) })));
        setError(null);
      })
      .catch((cause: unknown) => {
        if (!cancelled && requestGeneration === generation.current)
          setError(failureText(cause, 'could not load projects'));
      })
      .finally(() => {
        if (!cancelled && requestGeneration === generation.current) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [archived, tick, enabled]);

  return { projects, loading, error, reload };
}
