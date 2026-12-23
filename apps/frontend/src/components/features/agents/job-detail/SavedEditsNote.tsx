'use client';

import { useMemo } from 'react';
import { useLocale } from '@/components/providers';
import type { AgentEvent } from '../types';
import { fileNames, savedEdits } from './savedEdits';

/** Files named; the rest are counted. */
const NAMED = 3;

/**
 * What a run that stopped or failed changed before it ended, or nothing when no edit succeeded. In
 * the past tense: a command after an edit may have undone it.
 */
export function SavedEditsNote({ events }: { events: readonly AgentEvent[] }) {
  const { t, locale } = useLocale();
  const { count, paths } = useMemo(() => savedEdits(events), [events]);
  if (count === 0) return null;
  const names = fileNames(paths);
  const more = names.length - NAMED;
  const files = new Intl.ListFormat(locale, { type: 'conjunction' }).format([
    ...names.slice(0, NAMED),
    ...(more > 0
      ? [t(more === 1 ? 'outcome.moreFiles.one' : 'outcome.moreFiles.other', { count: more })]
      : []),
  ]);
  return (
    <p className="mt-2 text-xs text-secondary [overflow-wrap:anywhere]" title={paths.join('\n')}>
      <span className="font-medium text-foreground">
        {t(count === 1 ? 'outcome.editsSaved.one' : 'outcome.editsSaved.other', { count, files })}
      </span>{' '}
      {t('outcome.commandsMayEdit')}
    </p>
  );
}
