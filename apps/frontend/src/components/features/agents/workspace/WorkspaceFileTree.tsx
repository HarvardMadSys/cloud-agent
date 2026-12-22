'use client';

import { useT } from '@/components/providers';
import type { AgentJobFileEntryApi } from '@/lib/api/agents';

import type { WorkspaceDirectory } from './useWorkspaceFiles';
import { statusClass, type FileStatus } from './WorkspaceFileView';
import { FileGlyph } from './FileGlyph';
import { ErrorText } from '@/components/ui/ErrorText';

/** Directories first, then files, each alphabetical — the familiar tree order. */
function sortEntries(entries: AgentJobFileEntryApi[]): AgentJobFileEntryApi[] {
  return [...entries].sort((left, right) => {
    const leftDir = left.kind === 'directory' ? 0 : 1;
    const rightDir = right.kind === 'directory' ? 0 : 1;
    if (leftDir !== rightDir) return leftDir - rightDir;
    return left.name.localeCompare(right.name);
  });
}

function Caret({ open }: { open: boolean }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2.4}
      className={`h-3 w-3 shrink-0 text-gray-500 dark:text-gray-400 transition-transform duration-snappy ease-spring-snappy ${open ? 'rotate-90' : ''}`}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m9 18 6-6-6-6" />
    </svg>
  );
}

function StatusMark({ status }: { status?: FileStatus | null }) {
  if (!status) return null;
  return (
    <span
      title={status}
      className={`shrink-0 text-[12px] font-semibold uppercase ${statusClass(status)}`}
    >
      {status.charAt(0)}
    </span>
  );
}

export function TreeLevel({
  path,
  depth,
  directories,
  expanded,
  selected,
  onToggle,
  onRetry,
  onOpen,
}: {
  path: string;
  depth: number;
  directories: Record<string, WorkspaceDirectory>;
  expanded: Record<string, boolean>;
  selected: string | null;
  onToggle: (path: string) => void;
  onRetry: (path: string) => void;
  onOpen: (path: string) => void;
}) {
  const t = useT();
  const state = directories[path];
  const indent = { paddingLeft: `${0.5 + depth * 0.875}rem` };

  if (state?.error) {
    return (
      <div style={indent} className="space-y-1 py-1 pr-2 text-[12px]">
        <ErrorText role="alert">{state.error}</ErrorText>
        <button
          type="button"
          onClick={() => onRetry(path)}
          aria-label={t('workspaceFiles.retryFolder', { path: path || '/' })}
          className="rounded px-2 py-1 text-gray-600 hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus dark:text-gray-300 dark:hover:bg-white/10"
        >
          {t('workspaceFiles.retry')}
        </button>
      </div>
    );
  }
  if (!state?.entries) {
    return state?.loading ? (
      <p style={indent} className="py-1 pr-2 text-[12px] text-muted">
        {t('common.loading')}
      </p>
    ) : null;
  }
  // The host leaves out entries past its limit and names that are not UTF-8,
  // and says so; without this a partial folder reads as the whole of it.
  const incomplete = state.truncated ? (
    <p style={indent} className="py-1 pr-2 text-[12px] text-secondary">
      {t('workspaceFiles.listingIncomplete')}
    </p>
  ) : null;
  if (state.entries.length === 0) {
    return (
      incomplete ?? (
        <p style={indent} className="py-1 pr-2 text-[12px] text-secondary">
          {t('workspaceFiles.emptyFolder')}
        </p>
      )
    );
  }

  return (
    <>
      {sortEntries(state.entries).map((entry) => {
        const isDirectory = entry.kind === 'directory';
        const open = Boolean(expanded[entry.path]);
        const active = selected === entry.path;
        return (
          <div key={entry.path}>
            <button
              type="button"
              onClick={() => (isDirectory ? onToggle(entry.path) : onOpen(entry.path))}
              aria-expanded={isDirectory ? open : undefined}
              aria-current={active ? 'true' : undefined}
              aria-label={entry.path}
              data-workspace-file={isDirectory ? undefined : entry.path}
              title={entry.path}
              style={indent}
              className={`ui-focus-ring flex min-h-8 w-full items-center gap-2 rounded-md py-[5px] pr-2 text-left text-[13px] ${
                active
                  ? 'bg-gray-200/60 dark:bg-white/10 text-gray-900 dark:text-gray-50'
                  : 'text-gray-800 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-white/10'
              }`}
            >
              {isDirectory ? <Caret open={open} /> : <FileGlyph name={entry.name} />}
              <span className="min-w-0 flex-1 truncate">{entry.name}</span>
              <StatusMark status={entry.status ?? null} />
            </button>
            {isDirectory && open ? (
              <TreeLevel
                path={entry.path}
                depth={depth + 1}
                directories={directories}
                expanded={expanded}
                selected={selected}
                onToggle={onToggle}
                onRetry={onRetry}
                onOpen={onOpen}
              />
            ) : null}
          </div>
        );
      })}
      {incomplete}
    </>
  );
}
