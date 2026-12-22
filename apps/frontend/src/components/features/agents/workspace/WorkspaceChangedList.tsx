'use client';

import { useT } from '@/components/providers';
import { ErrorText } from '@/components/ui/ErrorText';
import { CHANGE_INK } from '@/components/features/agents/changeInks';

import type { AgentDiffFile } from '../types';
import { FileGlyph } from './FileGlyph';
import type { ChangeListFailure, WorkspaceChanges } from './useWorkspaceChanges';

export function basename(path: string): string {
  return path.split('/').filter(Boolean).pop() ?? path;
}

export function dirname(path: string): string {
  const parts = path.split('/').filter(Boolean);
  parts.pop();
  return parts.join('/');
}

function ListFailure({ failure, onRetry }: { failure: ChangeListFailure; onRetry: () => void }) {
  const t = useT();
  if (failure === 'too-large') {
    return (
      <p className="px-3 py-4 text-[12px] text-secondary">{t('workspaceFiles.changesTooMany')}</p>
    );
  }
  return (
    <div className="space-y-1 px-3 py-4 text-[12px]">
      <ErrorText role="alert">{t('workspaceFiles.changesFailed')}</ErrorText>
      <button
        type="button"
        onClick={onRetry}
        className="ui-focus-ring rounded px-2 py-1 text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-white/10"
      >
        {t('workspaceFiles.retry')}
      </button>
    </div>
  );
}

/** The workspace's changed files, by name. */
export function ChangedList({
  changes: { paths, failure, retry },
  details = [],
  selected,
  onOpen,
}: {
  changes: WorkspaceChanges;
  details?: AgentDiffFile[];
  selected: string | null;
  onOpen: (path: string) => void;
}) {
  const t = useT();
  if (failure) return <ListFailure failure={failure} onRetry={retry} />;
  if (!paths) {
    return (
      <p role="status" className="px-3 py-4 text-[12px] text-secondary">
        {t('conversationPage.loadingChanges')}
      </p>
    );
  }
  const rows = paths.map((path) => ({
    path,
    stat: details.find((file) => file.path === path),
  }));

  if (rows.length === 0) {
    return <p className="px-3 py-4 text-[12px] text-secondary">{t('workspaceFiles.noChanges')}</p>;
  }

  return (
    <>
      {rows.map((row) => (
        <button
          key={row.path}
          type="button"
          onClick={() => onOpen(row.path)}
          aria-label={row.path}
          aria-current={selected === row.path ? 'true' : undefined}
          data-workspace-file={row.path}
          title={row.path}
          className={`ui-focus-ring flex min-h-10 w-full items-center gap-2 rounded-md py-2 pl-2 pr-2 text-left text-[13px] ${
            selected === row.path
              ? 'bg-gray-200/60 dark:bg-white/10 text-gray-900 dark:text-gray-50'
              : 'text-gray-800 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-white/10'
          }`}
        >
          <FileGlyph name={basename(row.path)} />
          <span className="min-w-0 flex-1">
            <span className="block break-all">{basename(row.path)}</span>
            {dirname(row.path) ? (
              <span className="mt-0.5 block break-all text-[12px] text-secondary">
                {dirname(row.path)}
              </span>
            ) : null}
          </span>
          {row.stat ? (
            <span aria-hidden="true" className="shrink-0 font-mono text-[12px] text-secondary">
              <span className={CHANGE_INK.added}>+{row.stat.add}</span>{' '}
              <span className={CHANGE_INK.deleted}>−{row.stat.del}</span>
            </span>
          ) : null}
        </button>
      ))}
    </>
  );
}
