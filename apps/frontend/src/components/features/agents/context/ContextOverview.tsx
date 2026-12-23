'use client';

// The counts no card below repeats. While a run is live it also names the size of the latest
// request reported: a finished request's, since no CLI here reports how full its window is right
// now.

import { useLocale } from '@/components/providers';
import type { ContextPointApi, ThreadContextApi } from '@/lib/api/agents';
import { requestSize } from './requestSize';

function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-[13px] leading-5 text-secondary">{label}</dt>
      <dd className="mt-1 text-xl font-semibold leading-7 tracking-[-0.02em] tabular-nums text-foreground">
        {value}
      </dd>
    </div>
  );
}

export function ContextOverview({ view }: { view: ThreadContextApi }) {
  const { t, locale } = useLocale();
  // With nothing observed, a count of requests is unknown, not 0.
  const observed = view.coverage.attempts_observed > 0;
  const subagent = view.coverage.subagent_requests;
  let requests = observed ? view.coverage.main_requests.toLocaleString(locale) : '—';
  if (observed && subagent > 0) {
    requests += ` · ${t('context.requestsDetail', { count: subagent.toLocaleString(locale) })}`;
  }
  const size = (point: Pick<ContextPointApi, 'prompt_tokens' | 'turn_no'>) =>
    `${requestSize(point.prompt_tokens, t)} · ${t('context.peakDetail', { turn: point.turn_no })}`;
  // Requests were made, and none of them had its size reported.
  const unsized = view.coverage.main_requests > 0 ? t('context.sizeNotReported') : '—';
  const live = view.latest?.turn_active ? view.latest : null;
  return (
    <div data-context-section="" className="text-xs">
      <dl className="flex flex-wrap gap-x-12 gap-y-3">
        {live ? <Figure label={t('context.latestRequest')} value={size(live.point)} /> : null}
        <Figure label={t('context.requests')} value={requests} />
        <Figure label={t('context.peak')} value={view.peak ? size(view.peak) : unsized} />
      </dl>
      {live ? (
        <p role="status" className="mt-1 text-secondary">
          {t('context.turnActive')}
        </p>
      ) : null}
    </div>
  );
}
