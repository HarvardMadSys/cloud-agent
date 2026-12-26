'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents';
import {
  listNamedProjects,
  onNamedProjectsChanged,
  type NamedProjectApi,
} from '@/lib/api/projects';

export function useNamedProjects(
  userId?: string,
  config?: AgentConfigApi | null,
): {
  namedProjects: NamedProjectApi[];
  reload: () => void;
} {
  const [refreshed, setRefreshed] = useState<NamedProjectApi[] | null>(null);
  const [tick, setTick] = useState(0);
  const generation = useRef(0);

  const reload = useCallback(() => {
    generation.current += 1;
    setTick((value) => value + 1);
  }, []);

  useEffect(() => onNamedProjectsChanged(reload), [reload]);

  useEffect(() => {
    setRefreshed(null);
  }, [userId]);

  useEffect(() => {
    if (!userId || tick === 0) return undefined;
    const controller = new AbortController();
    const requestGen = generation.current;
    listNamedProjects(controller.signal)
      .then((projects) => {
        if (!controller.signal.aborted && requestGen === generation.current) {
          setRefreshed(projects);
        }
      })
      .catch(() => {
        // Keep the previous list when a background refresh fails.
      });
    return () => controller.abort();
  }, [userId, tick]);

  const initial = config?.named_projects;
  return { namedProjects: refreshed ?? (initial ? [...initial] : []), reload };
}
