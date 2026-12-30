'use client';

import { useT } from '@/components/providers';
import { ErrorText } from '@/components/ui/ErrorText';
import { failure, say } from '@/lib/i18n/translate';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { useAction } from '@/lib/useAction';

import { DetailSection, NoneRecorded, StoredRecords, type Reading } from './StepDetailParts';
import { saveLog } from '@/components/features/agents/taskLog';

export function RunRawTab({
  turnNo,
  attempts,
  ...reading
}: Reading & {
  turnNo: number;
  attempts: readonly AttemptLog[];
}) {
  const t = useT();
  const { busy, error, run } = useAction((cause) =>
    say(t, failure(cause, 'taskActions.downloadLogFailed')),
  );
  const count = attempts.reduce((sum, { spans }) => sum + spans.length, 0);
  return (
    <>
      <div className="flex items-center justify-between gap-2">
        <p className="text-secondary">
          {t(count === 1 ? 'runDetails.records.one' : 'runDetails.records.other', {
            count,
            number: turnNo,
          })}
        </p>
        <button
          type="button"
          disabled={attempts.length === 0}
          aria-disabled={busy || undefined}
          onClick={() => void run(() => saveLog(attempts, `run-${turnNo}-log.ndjson`, t))}
          className="ui-button ui-button-secondary ui-button-compact ui-button-held"
        >
          {t(busy ? 'taskActions.downloadingLog' : 'stepDetails.download')}
        </button>
      </div>
      {error ? (
        <ErrorText role="alert" className="text-[12px]">
          {error}
        </ErrorText>
      ) : null}
      {count === 0 ? <NoneRecorded note={t('runDetails.noRecords')} {...reading} /> : null}
      {attempts.map(({ attempt_id, attempt_no, spans }) => (
        <DetailSection
          key={attempt_id}
          title={t(
            spans.length === 1
              ? 'runDetails.attemptRecords.one'
              : 'runDetails.attemptRecords.other',
            { attempt: attempt_no, count: spans.length },
          )}
        >
          <StoredRecords spans={spans} />
        </DetailSection>
      ))}
    </>
  );
}
