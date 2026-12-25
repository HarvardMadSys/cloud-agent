'use client';

import { useLocale } from '@/components/providers';
import { cachedListFormat } from '@/lib/intlCache';
import { fileNames, type SavedEdits } from './savedEdits';

/** Files named; the rest are counted. */
const NAMED = 3;

/**
 * What a run that stopped or failed changed before it ended, or nothing when no edit succeeded. In
 * the past tense: a command after an edit may have undone it.
 */
export function SavedEditsNote({ edits: { count, paths } }: { edits: SavedEdits }) {
  const { t, locale } = useLocale();
  if (count === 0) return null;
  const names = fileNames(paths);
  const more = names.length - NAMED;
  const files = cachedListFormat(locale, 'conjunction', { type: 'conjunction' }).format([
    ...names.slice(0, NAMED),
    ...(more > 0
      ? [t(more === 1 ? 'outcome.moreFiles.one' : 'outcome.moreFiles.other', { count: more })]
      : []),
  ]);
  return (
    <p
      className="mt-2 text-xs font-medium text-foreground [overflow-wrap:anywhere]"
      title={paths.join('\n')}
    >
      {t(count === 1 ? 'outcome.editsSaved.one' : 'outcome.editsSaved.other', { count, files })}
    </p>
  );
}
