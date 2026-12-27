'use client';

import { useT } from '@/components/providers';
import { FilterChip } from '@/components/ui/FilterChip';
import type { AgentGitWorkspaceApi } from '@/lib/api/agents';
import '@/lib/i18n/dictionaries/taskPage';
import type { AgentDiffFile, AgentJobRepository } from '../types';

export interface GitRepoPill {
  mountPath: string;
  repo: string;
  count: number;
}

export function pathMatchesMount(path: string, mountPath: string): boolean {
  return path === mountPath || path.startsWith(`${mountPath}/`);
}

export function gitRepoPills(
  live: AgentGitWorkspaceApi | null,
  files: readonly AgentDiffFile[],
  jobRepos?: readonly AgentJobRepository[],
): GitRepoPill[] {
  const leftOut = live?.left_out ?? [];
  if (live?.repositories?.length) {
    return live.repositories.map((entry) => {
      const fileMatches = files.filter((file) => pathMatchesMount(file.path, entry.mount_path));
      const omittedMatches = leftOut.filter((item) =>
        pathMatchesMount(item.path, entry.mount_path),
      );
      const count = live.available
        ? fileMatches.length + omittedMatches.length
        : entry.change_count;
      return {
        mountPath: entry.mount_path,
        repo: entry.repo,
        count,
      };
    });
  }
  if (jobRepos?.length) {
    return jobRepos.map((entry) => ({
      mountPath: entry.mountPath,
      repo: entry.repo,
      count: files.filter((file) => pathMatchesMount(file.path, entry.mountPath)).length,
    }));
  }
  return [];
}

export function filterGitWorkspaceByMount(
  live: AgentGitWorkspaceApi | null,
  files: AgentDiffFile[],
  mountPath: string | null,
): { files: AgentDiffFile[]; view: AgentGitWorkspaceApi | null } {
  if (!mountPath) return { files, view: live };
  const filteredFiles = files.filter((file) => pathMatchesMount(file.path, mountPath));
  if (!live) return { files: filteredFiles, view: null };
  const sub = live.repositories?.find((entry) => entry.mount_path === mountPath);
  const filteredLeftOut = (live.left_out ?? []).filter((item) =>
    pathMatchesMount(item.path, mountPath),
  );
  return {
    files: filteredFiles,
    view: {
      ...live,
      branch: sub?.branch ?? live.branch,
      commits: sub?.commits ?? [],
      left_out: filteredLeftOut,
      change_count: filteredFiles.length + filteredLeftOut.length,
    },
  };
}

export function GitRepoFilterBar({
  pills,
  totalCount,
  selected,
  onSelect,
}: {
  pills: GitRepoPill[];
  totalCount: number;
  selected: string | null;
  onSelect: (mountPath: string | null) => void;
}) {
  const t = useT();
  if (pills.length === 0) return null;

  return (
    <div
      role="group"
      aria-label={t('gitPanel.repoFilter')}
      className="sticky top-0 z-10 -mx-1 flex flex-wrap items-center gap-1.5 bg-surface/95 px-1 py-1 backdrop-blur"
    >
      <FilterChip pressed={selected === null} onClick={() => onSelect(null)}>
        {t('gitPanel.allRepos', { count: totalCount })}
      </FilterChip>
      {pills.map((pill) => (
        <FilterChip
          key={pill.mountPath}
          title={`${pill.repo} (/workspace/${pill.mountPath})`}
          pressed={selected === pill.mountPath}
          count={`(${pill.count})`}
          onClick={() => onSelect(selected === pill.mountPath ? null : pill.mountPath)}
        >
          <span className="font-mono">{pill.mountPath}</span>
        </FilterChip>
      ))}
    </div>
  );
}
