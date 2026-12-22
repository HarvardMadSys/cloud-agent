'use client';

import Link from 'next/link';
import { useLocale } from '@/components/providers';
import { ErrorText } from '@/components/ui/ErrorText';
import { FLIP_KEY } from '@/lib/useFlipRows';
import { ARCHIVE_FOCUS, ArchiveIcon } from './ArchiveControls';

const SOFT_BUTTON = `inline-flex items-center justify-center gap-1.5 rounded-lg bg-gray-100 px-3 py-2 text-xs font-medium text-gray-700 ui-press hover:bg-gray-200 disabled:opacity-50 dark:bg-white/5 dark:text-gray-200 dark:hover:bg-white/10 ${ARCHIVE_FOCUS}`;
export const TEXT_BUTTON = `ui-press-wide rounded px-1 py-1 text-xs font-medium ui-link disabled:opacity-50 ${ARCHIVE_FOCUS}`;

/** What the last action on the archive did. */
export type Notice =
  | { kind: 'unarchived'; ids: string[]; href: string }
  | { kind: 'deleted'; count: number }
  | { kind: 'undone' };

/** Says what the last action did, over the list it changed, with a way back. */
export function ArchiveNotice({
  notice,
  disabled,
  onUndo,
  onDismiss,
}: {
  notice: Notice;
  disabled: boolean;
  onUndo: () => void;
  onDismiss: () => void;
}) {
  const { t } = useLocale();
  let noticeText = '';
  if (notice?.kind === 'unarchived') {
    noticeText = t(notice.ids.length === 1 ? 'archive.unarchivedOne' : 'archive.unarchived', {
      count: notice.ids.length,
    });
  } else if (notice?.kind === 'deleted') {
    noticeText = t(notice.count === 1 ? 'archive.deletedOne' : 'archive.deleted', {
      count: notice.count,
    });
  } else if (notice?.kind === 'undone') {
    noticeText = t('archive.undone');
  }

  return (
    <div
      {...{ [FLIP_KEY]: 'notice' }}
      className="ui-arrive mt-5 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-gray-200 bg-gray-50 px-3 py-2.5 dark:border-white/10 dark:bg-white/5"
    >
      <ArchiveIcon name="check" className="h-4 w-4 shrink-0 text-status-success" />
      <p role="status" className="min-w-0 flex-1 text-xs text-gray-700 dark:text-gray-200">
        {noticeText}
      </p>
      {notice.kind === 'unarchived' ? (
        <>
          <Link href={notice.href} className={TEXT_BUTTON}>
            {t('archive.view')}
          </Link>
          <button type="button" disabled={disabled} onClick={onUndo} className={TEXT_BUTTON}>
            {t('archive.undo')}
          </button>
        </>
      ) : null}
      <button
        type="button"
        aria-label={t('archive.dismiss')}
        disabled={disabled}
        onClick={onDismiss}
        className={`ui-press rounded-md p-1.5 text-muted hover:bg-surface-hover hover:text-foreground ${ARCHIVE_FOCUS}`}
      >
        <ArchiveIcon name="close" />
      </button>
    </div>
  );
}

/** Nothing is archived, or nothing matches the filters. */
export function ArchiveEmpty({ filtered, onClear }: { filtered: boolean; onClear: () => void }) {
  const { t } = useLocale();
  return (
    <div className="ui-enter rounded-xl border border-dashed border-gray-200 px-5 py-16 text-center dark:border-white/10">
      <ArchiveIcon
        name={filtered ? 'search' : 'archive'}
        className="mx-auto mb-4 h-7 w-7 text-gray-300 dark:text-gray-600"
      />
      <h2 className="text-sm font-medium text-gray-700 dark:text-gray-200">
        {t(filtered ? 'archive.noResults' : 'archive.empty')}
      </h2>
      <p className="mt-2 text-xs text-secondary">
        {t(filtered ? 'archive.noResultsHint' : 'archive.emptyHint')}
      </p>
      {filtered ? (
        <button type="button" onClick={onClear} className={`mt-3 ${TEXT_BUTTON}`}>
          {t('archive.clearFilters')}
        </button>
      ) : null}
    </div>
  );
}

/** The archive could not be read, and there is no earlier list to keep. */
export function ArchiveLoadFailed({ onRetry }: { onRetry: () => void }) {
  const { t } = useLocale();
  return (
    <div
      role="alert"
      className="rounded-xl border border-red-100 p-6 text-center dark:border-red-500/20"
    >
      <ErrorText className="text-xs">{t('archive.loadFailed')}</ErrorText>
      <button type="button" onClick={onRetry} className={`mt-3 ${SOFT_BUTTON}`}>
        {t('archive.retry')}
      </button>
    </div>
  );
}
