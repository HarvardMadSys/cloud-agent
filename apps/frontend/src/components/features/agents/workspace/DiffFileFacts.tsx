'use client';

import { useT } from '@/components/providers';

import type { DiffFileFact } from './diffDisplay';
import { CHANGE_INK } from '@/components/features/agents/changeInks';

const FACT_CLASS: Record<DiffFileFact['kind'], string> = {
  added: CHANGE_INK.added,
  deleted: CHANGE_INK.deleted,
  typeChanged: 'text-amber-700 dark:text-amber-400',
  renamed: 'text-muted',
  copied: 'text-muted',
  modeChanged: 'text-muted',
  binary: 'text-muted',
};

function factLabel(t: ReturnType<typeof useT>, fact: DiffFileFact): string {
  if (fact.kind === 'renamed') return t('gitPanel.fact.renamed', { path: fact.from });
  if (fact.kind === 'copied') return t('gitPanel.fact.copied', { path: fact.from });
  if (fact.kind === 'modeChanged')
    return t('gitPanel.fact.modeChanged', { from: fact.from, to: fact.to });
  return t(`gitPanel.fact.${fact.kind}`);
}

/**
 * What Git's header lines said about a file, as small labels above its diff,
 * and a note when the file has no lines to show.
 */
export function DiffFileFacts({ facts, empty }: { facts: DiffFileFact[]; empty: boolean }) {
  const t = useT();
  if (!facts.length && !empty) return null;
  const binary = facts.some((fact) => fact.kind === 'binary');
  return (
    <div
      className={`flex flex-wrap items-center gap-1.5 px-4 py-2 text-[12px] ${empty ? '' : 'border-b border-border'}`}
    >
      {facts.map((fact) => (
        <span
          key={fact.kind}
          className={`max-w-full break-all rounded bg-surface-muted px-1.5 py-0.5 font-medium ring-1 ring-border ${FACT_CLASS[fact.kind]}`}
        >
          {factLabel(t, fact)}
        </span>
      ))}
      {empty ? (
        <span className="text-secondary">
          {t(binary ? 'gitPanel.binaryNotShown' : 'gitPanel.noLineChanges')}
        </span>
      ) : null}
    </div>
  );
}
