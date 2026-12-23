'use client';

import { useT } from '@/components/providers';
import type { RecordedFileSelection } from '../conversation/recordedTurnOutputs';
import { DIFF_LINE } from '../changeInks';
import { DiffFileFacts } from './DiffFileFacts';
import { diffDisplay } from './diffDisplay';

/** A recorded turn's own diff, never the shared workspace's current one. */
export function RecordedDiffPanel({
  selection,
  turnNo,
  onClose,
}: {
  selection: RecordedFileSelection;
  turnNo: number;
  onClose: () => void;
}) {
  const t = useT();
  const { lines, facts } = diffDisplay(selection.file);
  return (
    <section className="space-y-3" aria-label={t('turnResults.recordedTurn', { number: turnNo })}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-medium text-foreground">
          {t('turnResults.recordedTurn', { number: turnNo })}
        </h2>
        <button type="button" className="ui-button ui-button-secondary" onClick={onClose}>
          {t('turnResults.backToWorkspace')}
        </button>
      </div>
      <p className="text-xs text-secondary">{t('turnResults.recordedHint')}</p>
      <div className="ui-card overflow-hidden" data-recorded-job-id={selection.jobId}>
        <div className="border-b border-border px-4 py-3 font-mono text-xs text-foreground break-all">
          {selection.file.path}
        </div>
        <DiffFileFacts facts={facts} empty={!lines.length} />
        {lines.length ? (
          <pre
            tabIndex={0}
            role="region"
            aria-label={t('gitPanel.diffFor', { path: selection.file.path })}
            className="ui-focus-ring max-h-[34rem] overflow-auto font-mono text-xs leading-relaxed"
          >
            <code>
              {lines.map((line, index) => (
                <span key={index} className={`block min-w-max px-4 ${DIFF_LINE[line.marker]}`}>
                  {line.text || ' '}
                </span>
              ))}
            </code>
          </pre>
        ) : null}
      </div>
    </section>
  );
}
