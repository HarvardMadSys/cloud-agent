'use client';

import Link from 'next/link';
import { useLocale } from '@/components/providers';
import { EmptyState } from '@/components/ui/EmptyState';
import { CheckCircleIcon, CloseIcon, SearchIcon } from '@/components/ui/icons';
import { FLIP_KEY } from '@/lib/useFlipRows';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { Nimbo } from '../composer/nimbo/Nimbo';
import { ARCHIVE_FOCUS } from './ArchiveControls';
import { IconButton } from '@/components/ui/IconButton';

export const TEXT_BUTTON = `ui-press-wide rounded px-1 py-1 text-xs font-medium ui-link disabled:opacity-50 ${ARCHIVE_FOCUS}`;

/** What the last action on the archive did. */
export type Notice =
  | { kind: 'unarchived'; ids: string[]; href: string }
  | { kind: 'deleted'; count: number }
  | { kind: 'undone' };

/** Says what the last action did, over the list it changed, with a way back. */
export function ArchiveNotice({
  notice,
  held,
  onUndo,
  onDismiss,
}: {
  notice: Notice;
  /** While the list is read or changed. */
  held: boolean;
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
      <CheckCircleIcon className="text-status-success" />
      <p role="status" className="min-w-0 flex-1 text-xs text-gray-700 dark:text-gray-200">
        {noticeText}
      </p>
      {notice.kind === 'unarchived' ? (
        <>
          <Link href={notice.href} className={TEXT_BUTTON}>
            {t('archive.view')}
          </Link>
          <button
            type="button"
            data-focus="undo"
            aria-disabled={held}
            onClick={() => {
              if (!held) onUndo();
            }}
            className={`${TEXT_BUTTON} ui-button-held`}
          >
            {t('archive.undo')}
          </button>
        </>
      ) : null}
      <IconButton label={t('archive.dismiss')} data-focus="dismiss" onClick={onDismiss} size="sm">
        <CloseIcon />
      </IconButton>
    </div>
  );
}

/** Nothing is archived, or nothing matches the filters. */
export function ArchiveEmpty({ filtered, onClear }: { filtered: boolean; onClear: () => void }) {
  const { t } = useLocale();
  return (
    <EmptyState as="div" boxed className="ui-enter text-xs">
      <div className="py-10">
        <span className="mx-auto mb-4 flex w-fit text-muted">
          {filtered ? <SearchIcon size={20} /> : <Nimbo standing rest="asleep" />}
        </span>
        <h2 className="text-sm font-medium text-foreground">
          {t(filtered ? 'archive.noResults' : 'archive.empty')}
        </h2>
        {filtered ? (
          <button type="button" onClick={onClear} className={`mt-3 ${TEXT_BUTTON}`}>
            {t('archive.clearFilters')}
          </button>
        ) : null}
      </div>
    </EmptyState>
  );
}

/** The archive could not be read, and there is no earlier list to keep. */
export function ArchiveLoadFailed({ onRetry }: { onRetry: () => void }) {
  const { t } = useLocale();
  return (
    <RetryNotice
      layout="center"
      className="rounded-xl border border-status-error/20 p-6 text-xs"
      message={t('archive.loadFailed')}
      onRetry={onRetry}
    />
  );
}
