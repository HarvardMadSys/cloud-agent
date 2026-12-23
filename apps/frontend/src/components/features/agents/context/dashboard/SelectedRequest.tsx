'use client';

// The selected request under the chart: what the provider reported for it, and the ways to its step
// and its run. What it carried is in the browser beside it.

import { useLocale } from '@/components/providers';
import type { ContextPointApi } from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';
import type { OpenPoint, OpenTurn } from '../ContextSections';
import { signedTokens } from '../contextPresent';
import { requestSize } from '../requestSize';

const BUTTON = 'ui-button min-h-8 px-2.5 text-xs [@media(pointer:coarse)]:min-h-11';

export function SelectedRequest({
  point,
  onOpenPoint,
  onOpenTurn,
}: {
  point: ContextPointApi | null;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t } = useLocale();
  if (!point) return null;
  const facts = [
    t('context.cacheSplit', {
      read: formatTokens(point.cache_read_tokens),
      write: formatTokens(point.cache_write_tokens),
      uncached: formatTokens(point.uncached_input_tokens),
    }),
    t('context.output', { tokens: formatTokens(point.output_tokens) }),
  ];
  const change: string[] = [];
  if (point.delta_tokens !== null) {
    change.push(t('context.delta', { delta: signedTokens(point.delta_tokens, formatTokens) }));
  }
  if (point.after_compaction) change.push(t('context.change.afterCompaction'));
  return (
    <div
      role="group"
      aria-label={t('dashboard.selected')}
      className="mt-4 rounded-lg bg-surface-muted px-3 py-2.5 text-[12px] leading-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <p
          className="text-[13px] font-medium tabular-nums text-foreground"
          title={t('dashboard.window.observedNote')}
        >
          {t('context.point', {
            index: point.index + 1,
            turn: point.turn_no,
            tokens: requestSize(point.prompt_tokens, t),
          })}
        </p>
        <div className="-mr-1 flex shrink-0 gap-1">
          <button
            type="button"
            onClick={() =>
              onOpenPoint({ jobId: point.job_id, turnNo: point.turn_no, eventId: point.event_id })
            }
            className={`${BUTTON} ui-button-secondary`}
          >
            {t('context.openStep')}
          </button>
          <button
            type="button"
            onClick={() => onOpenTurn(point.job_id, point.turn_no)}
            className={`${BUTTON} ui-button-ghost`}
          >
            {t('context.openTurn')}
          </button>
        </div>
      </div>
      <p className="tabular-nums text-secondary">
        {change.length > 0 ? (
          <span className="mr-3 text-foreground">{change.join(' · ')}</span>
        ) : null}
        <span title={t('dashboard.selected.providerTip')}>{facts.join(' · ')}</span>
        {point.model ? (
          <>
            {/* The dot stays on the line before when the name goes to the next one. */}
            {'\u00a0· '}
            <span className="whitespace-nowrap">{point.model}</span>
          </>
        ) : null}
      </p>
    </div>
  );
}
