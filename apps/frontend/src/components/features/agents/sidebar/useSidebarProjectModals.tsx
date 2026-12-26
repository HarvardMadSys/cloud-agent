'use client';

import { useCallback, useState } from 'react';
import { getAgentConfig } from '@/lib/api/agents';
import { getNamedProject, type NamedProjectApi } from '@/lib/api/projects';
import { namedProjectId } from '@/lib/temporaryWorkspace';
import { DeferredProjectDialog } from '../projects/DeferredProjectDialog';
import { DeleteProjectDialog } from '../projects/DeleteProjectDialog';
import type { SidebarProject } from '../useAgentProjects';

export interface SidebarProjectModalsState {
  editing: {
    project: NamedProjectApi;
    repos: string[];
    tab: 'repositories' | 'environment';
  } | null;
  deleting: Pick<NamedProjectApi, 'id' | 'name'> | null;
  openEdit: (folder: SidebarProject, tab: 'repositories' | 'environment') => void;
  openDelete: (folder: SidebarProject) => void;
  closeEdit: () => void;
  closeDelete: () => void;
  onChanged: () => void;
}

function fallbackProject(folder: SidebarProject, id: string): NamedProjectApi {
  return {
    id,
    name: folder.project_name ?? id,
    revision: folder.project_revision ?? 1,
    repositories: (folder.repositories ?? []).map((item, idx) => ({
      repo: item.repo,
      mount_path: item.mount_path,
      ordinal: item.ordinal ?? idx,
    })),
    task_count: folder.task_count,
    active_count: folder.active_count,
    last_activity_at: folder.last_activity_at ?? null,
    created_at: null,
    updated_at: null,
  };
}

export function useSidebarProjectModals(reloadProjects: () => void): SidebarProjectModalsState {
  const [editing, setEditing] = useState<SidebarProjectModalsState['editing']>(null);
  const [deleting, setDeleting] = useState<SidebarProjectModalsState['deleting']>(null);

  const openEdit = useCallback((folder: SidebarProject, tab: 'repositories' | 'environment') => {
    const id = folder.project_id ?? namedProjectId(folder.repo);
    if (!id) return;
    void Promise.all([
      getNamedProject(id).catch(() => fallbackProject(folder, id)),
      getAgentConfig()
        .then((cfg) => cfg.repos)
        .catch(() => [] as string[]),
    ]).then(([project, repos]) => {
      setEditing({ project, repos, tab });
    });
  }, []);

  const openDelete = useCallback((folder: SidebarProject) => {
    const id = folder.project_id ?? namedProjectId(folder.repo);
    if (!id) return;
    setDeleting({ id, name: folder.project_name ?? id });
  }, []);

  return {
    editing,
    deleting,
    openEdit,
    openDelete,
    closeEdit: () => setEditing(null),
    closeDelete: () => setDeleting(null),
    onChanged: reloadProjects,
  };
}

export function projectFolderActions(folder: SidebarProject, modals: SidebarProjectModalsState) {
  if (!folder.project_id) return {};
  return {
    onEditProject: (tab: 'repositories' | 'environment') => modals.openEdit(folder, tab),
    onDeleteProject: () => modals.openDelete(folder),
  };
}

export function SidebarProjectModals({
  shown = true,
  modals,
}: {
  shown?: boolean;
  modals: SidebarProjectModalsState;
}) {
  if (!shown) return null;
  return (
    <>
      {modals.editing ? (
        <DeferredProjectDialog
          project={modals.editing.project}
          availableRepos={modals.editing.repos}
          initialTab={modals.editing.tab}
          onClose={modals.closeEdit}
          onSaved={() => modals.onChanged()}
        />
      ) : null}
      {modals.deleting ? (
        <DeleteProjectDialog
          project={modals.deleting}
          onClose={modals.closeDelete}
          onDeleted={() => modals.onChanged()}
        />
      ) : null}
    </>
  );
}
