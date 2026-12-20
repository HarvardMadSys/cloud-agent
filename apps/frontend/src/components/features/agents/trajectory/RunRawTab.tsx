'use client';

// The run panel's Raw tab: one turn's stored events, grouped by attempt, and
// a download of all of them.

import { useT } from '@/components/providers';
import type { AgentThreadEventApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';

import { DetailSection, DownloadButton, EmptyNote, StoredRecord } from './StepDetailParts';

/**
 * The heading of one attempt's events in the Raw tab: numbered within its
 * turn, or, when the page has no number for it, called by its id. One event
 * is "1 event".
 */
function attemptEventsTitle(
  t: Translator,
  attemptId: number,
  count: number,
  attemptNo: number | undefined,
): string {
  const one = count === 1;
  if (attemptNo === undefined) {
    return t(one ? 'runDetails.attemptIdEvents.one' : 'runDetails.attemptIdEvents.other', {
      id: attemptId,
      count,
    });
  }
  return t(one ? 'runDetails.attemptEvents.one' : 'runDetails.attemptEvents.other', {
    attempt: attemptNo,
    count,
  });
}

/** The Raw tab's content, for the panel that holds it. */
export function RunRawTab({
  turnNo,
  runEvents,
  attempts,
  attemptNumbers,
}: {
  turnNo: number;
  /** The turn's own events. */
  runEvents: AgentThreadEventApi[];
  /** The same events by attempt id, in the order of the ids. */
  attempts: Array<[number, AgentThreadEventApi[]]>;
  /** Each attempt's number within the turn, by its id, where the page knows it. */
  attemptNumbers: Map<number, number>;
}) {
  const t = useT();
  const log = runEvents.map((event) => JSON.stringify(event)).join('\n');
  return (
    <>
      <div className="flex items-center justify-between gap-2">
        <p className="text-gray-500 dark:text-gray-400">
          {t(runEvents.length === 1 ? 'runDetails.events.one' : 'runDetails.events.other', {
            count: runEvents.length,
            number: turnNo,
          })}
        </p>
        <DownloadButton text={log} filename={`run-turn-${turnNo}-events.ndjson`} />
      </div>
      {attempts.length === 0 ? (
        <EmptyNote>{t('runDetails.noEvents')}</EmptyNote>
      ) : (
        attempts.map(([attemptId, list]) => (
          <DetailSection
            key={attemptId}
            title={attemptEventsTitle(t, attemptId, list.length, attemptNumbers.get(attemptId))}
          >
            <div className="space-y-1.5">
              {list.map((event) => (
                <StoredRecord
                  key={event.id}
                  title={`#${event.id} · ${event.event_type} · seq ${event.seq}`}
                  event={event}
                />
              ))}
            </div>
          </DetailSection>
        ))
      )}
      <p className="text-[12px] text-muted">{t('runDetails.exportNote', { number: turnNo })}</p>
    </>
  );
}
