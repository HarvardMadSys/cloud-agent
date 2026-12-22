'use client';

// One line over the dashboard with the counts no card below repeats: the
// conversation's main-agent requests (and the subagents' own), its largest
// request and, while a run is live, the size of the latest request reported.
// That size is a finished request's, named so: no CLI here reports how full its
// window is at the moment. Compactions are counted on the Context events filter.

import { useLocale } from '@/components/providers';
import type { ThreadContextApi } from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';

function Fact({ label, value }: { label: string; value: string }) {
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
  const size = (point: { prompt_tokens: number; turn_no: number } | null | undefined) =>
    point
      ? `${formatTokens(point.prompt_tokens)} · ${t('context.peakDetail', { turn: point.turn_no })}`
      : '—';
  const live = view.latest?.turn_active ? view.latest : null;
  return (
    <div data-context-section="" className="text-xs">
      <dl className="flex flex-wrap gap-x-12 gap-y-3">
        {live ? <Fact label={t('context.latestRequest')} value={size(live.point)} /> : null}
        <Fact label={t('context.requests')} value={requests} />
        <Fact label={t('context.peak')} value={size(view.peak)} />
      </dl>
      {live ? (
        <p role="status" className="mt-1 text-secondary">
          {t('context.turnActive')}
        </p>
      ) : null}
    </div>
  );
}
