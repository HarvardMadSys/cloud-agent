'use client';

import { useEffect, useState } from 'react';
import { useT } from '@/components/providers';
import {
  getNamedProject,
  getNamedProjectEnvironment,
  type NamedProjectApi,
} from '@/lib/api/projects';
import type { EnvironmentSelection } from '../environment/useEnvironmentChoice';
import { DeferredProjectDialog } from './DeferredProjectDialog';

/**
 * Syncs a selected Named Project's built-in 1:1 environment status into `TaskComposer`
 * and opens `ProjectDialog` directly on the `Environment` tab when triggered.
 */
export function ProjectEnvironmentBridge({
  projectId,
  project,
  availableRepos,
  open,
  onClose,
  onChange,
  onStatusChange,
  onSummaryChange,
  onProjectSaved,
}: {
  projectId: string;
  project: NamedProjectApi | null;
  availableRepos: string[];
  open: boolean;
  onClose: () => void;
  onChange: (selection: EnvironmentSelection | null) => void;
  onStatusChange: (status: 'loading' | 'ready' | 'error') => void;
  onSummaryChange: (summary: string, chosen: boolean) => void;
  onProjectSaved?: (saved: NamedProjectApi) => void;
}) {
  const t = useT();
  const [reload, setReload] = useState(0);
  const [loadedProject, setLoadedProject] = useState<NamedProjectApi | null>(project);

  useEffect(() => {
    if (project) setLoadedProject(project);
  }, [project]);

  useEffect(() => {
    const controller = new AbortController();
    onChange(null);
    onStatusChange('loading');
    Promise.all([
      getNamedProjectEnvironment(projectId, controller.signal),
      project ? Promise.resolve(project) : getNamedProject(projectId, controller.signal),
    ])
      .then(([envRes, proj]) => {
        if (controller.signal.aborted) return;
        setLoadedProject(proj);
        onStatusChange('ready');
        const configured = envRes.environment.revision > 0;
        onSummaryChange(configured ? proj.name : t('projects.builtinEnvironment'), configured);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        onStatusChange('ready');
        onSummaryChange(t('projects.builtinEnvironment'), false);
      });
    return () => controller.abort();
  }, [projectId, project, reload, onChange, onStatusChange, onSummaryChange, t]);

  if (!open || !loadedProject) return null;

  return (
    <DeferredProjectDialog
      project={loadedProject}
      availableRepos={availableRepos}
      initialTab="environment"
      onClose={onClose}
      onSaved={(saved) => {
        setLoadedProject(saved);
        onProjectSaved?.(saved);
      }}
      onEnvironmentSaved={() => setReload((value) => value + 1)}
    />
  );
}
