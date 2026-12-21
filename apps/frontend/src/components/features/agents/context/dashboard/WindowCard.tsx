'use client';

// The selected request's context, Current-Context style. Layout adapted from
// bowenliang123/dsh-context `currentComposition.tsx` (Apache-2.0, commit
// 32982aa6aa2c70fbda6b81281de98a72ea625001). dsh-context draws one bar because
// it knows every category's size; here two tracks keep two kinds of number
// apart:
//
// 1. Observed (exact): the request's input as the provider reported it, on the
//    window the CLI reported. No window, no percentage.
// 2. Recorded (estimate): the request's ledger (`requestLedger`), the same parts
//    and total the Context browser lists: the measured system prompt and tool
//    schemas, the platform's wrapping and the stored content, by category.
//    Where it covers less than the observed input, a hatch marks the part no
//    record explains without a number or a category; where it is larger, the
//    card says so. A part nothing measured is named as not recorded.
//
// It is the latest *observed* request (or the one selected), never live. For
// the latest it says what the next request sends if the conversation
// continues: these parts again, with this request's reply and what came after
// it. Nothing records the next request itself. From 70% of a reported window
// it warns that the agent may then compact the conversation. A finished run
// can still get a follow-up, so both stay after it ends. For another request
// it offers the latest.

import { useLocale } from '@/components/providers';
import { TERM_CLASS } from '@/components/ui/Term';
import type { ContextPointApi, LatestContextApi } from '@/lib/api/agents';
import { relativeTime } from '@/components/features/settings/usagePresent';
import type { TranslationKey } from '@/lib/i18n/translate';
import { formatTokenEstimate, formatTokens } from '@/lib/metricFormat';
import { DashCard, shareText } from './DashCard';
import { labelOf, swatchOf } from './palette';
import { requestLedger, type RequestLedger } from './requestLedger';
import type { LoadedComposition } from './useComposition';

interface Coverage {
  parts: { key: string; tokens: number; widthPct: number }[];
  estimate: number;
  /** Hatched width, % of the track: what no record explains. */
  uncoveredPct: number;
  exceeds: boolean;
}

/** Track 2's geometry: the ledger's parts on the observed size, or on a larger estimate. */
export function coverageOf(
  parts: { key: string; tokens: number }[],
  observed: number,
): Coverage | null {
  const estimate = parts.reduce((sum, part) => sum + Math.max(0, part.tokens), 0);
  if (estimate <= 0) return null;
  const scale = Math.max(estimate, observed);
  return {
    parts: parts
      .filter((part) => part.tokens > 0)
      .map((part) => ({ ...part, widthPct: (part.tokens / scale) * 100 })),
    estimate,
    uncoveredPct: estimate < observed ? ((observed - estimate) / observed) * 100 : 0,
    exceeds: estimate > observed,
  };
}

/** From this share of a reported window, the latest request's card warns of a compaction. */
export const COMPACTION_WARNING_SHARE = 0.7;

export function WindowCard({
  point,
  latest,
  composition,
  nowMs,
  onSelect,
}: {
  point: ContextPointApi | null;
  latest: LatestContextApi | null;
  /** The request's composition, as the dashboard read it for the browser too. */
  composition: LoadedComposition;
  nowMs: number;
  /** Select a request, as the trend does. */
  onSelect?: (index: number) => void;
}) {
  const { t, locale } = useLocale();
  if (!point) {
    return (
      <DashCard title={t('dashboard.window.title')}>
        <p className="text-xs text-muted">{t('context.empty')}</p>
      </DashCard>
    );
  }
  const isLatest = latest?.point.index === point.index;
  const window = point.context_window && point.context_window > 0 ? point.context_window : null;
  const observed = point.prompt_tokens;
  const usedPct = window ? Math.min(100, (observed / window) * 100) : null;
  const meta = [
    t('context.compactionTurn', { turn: point.turn_no }),
    point.at ? relativeTime(point.at, nowMs, locale) : null,
    point.model,
  ];
  const size = window
    ? ` / ${formatTokens(window)} ${t('dashboard.window.tokens')}`
    : ` ${t('dashboard.window.tokens')}`;
  return (
    <DashCard
      title={t(isLatest ? 'dashboard.window.latest' : 'dashboard.window.selected')}
      aside={<span className="text-[12px] text-muted">{meta.filter(Boolean).join(' · ')}</span>}
    >
      <p className="tabular-nums text-foreground" title={t('dashboard.window.observedNote')}>
        <b className="text-lg">{formatTokens(observed)}</b>
        <span className="text-xs text-muted">{size}</span>
        {usedPct !== null ? (
          <span className="ml-2 text-sm font-semibold">{`${usedPct.toFixed(1)}%`}</span>
        ) : null}
      </p>
      <ObservedTrack observed={observed} window={window} />
      <RecordedTrack
        composition={point.event_id === null ? null : composition}
        observed={observed}
      />
      {isLatest && latest?.compacted_after ? (
        <p className="mt-1 text-[12px] text-muted">{t('context.compactedAfter')}</p>
      ) : null}
      <NextRequest latest={latest} isLatest={isLatest} window={window} onSelect={onSelect} />
    </DashCard>
  );
}

/**
 * What the next request sends, under the latest request; a way back to the
 * latest under any other. After a compaction that came later, the card's own
 * note says that instead.
 */
function NextRequest({
  latest,
  isLatest,
  window,
  onSelect,
}: {
  latest: LatestContextApi | null;
  isLatest: boolean;
  window: number | null;
  onSelect?: (index: number) => void;
}) {
  const { t } = useLocale();
  if (!latest) return null;
  if (!isLatest) {
    if (!onSelect) return null;
    return (
      <button
        type="button"
        onClick={() => onSelect(latest.point.index)}
        className="ui-focus-ring mt-2 rounded text-[12px] text-accent hover:underline [@media(pointer:coarse)]:min-h-11"
      >
        {t('dashboard.window.showLatest')}
      </button>
    );
  }
  if (latest.compacted_after) return null;
  const share = window ? latest.point.prompt_tokens / window : null;
  return (
    <>
      <p className="mt-2 text-[12px] text-muted">
        <b className="font-semibold text-foreground">{t('dashboard.window.nextLead')}</b>{' '}
        {t('dashboard.window.next')}
      </p>
      {share !== null && share >= COMPACTION_WARNING_SHARE ? (
        <p className="mt-1 rounded-md border border-amber-300 bg-amber-50 px-2 py-1 text-[12px] text-amber-800 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-300">
          {t('dashboard.window.nearFull', { pct: `${Math.round(Math.min(1, share) * 100)}%` })}
        </p>
      ) : null}
    </>
  );
}

function ObservedTrack({ observed, window }: { observed: number; window: number | null }) {
  const { t } = useLocale();
  let label = t('contextInsights.windowNotReported');
  let note = t('dashboard.window.noWindow');
  if (window) {
    label = t('dashboard.window.observedAria', {
      used: formatTokens(observed),
      window: formatTokens(window),
    });
    note = t('dashboard.window.free', { free: formatTokens(Math.max(0, window - observed)) });
  }
  return (
    <div className="mt-2">
      <TrackHeader name={t('dashboard.window.observedTrack')} value={note} />
      <div
        role="img"
        aria-label={label}
        className="relative mt-0.5 h-2.5 overflow-hidden rounded-full bg-surface-muted"
      >
        {/* No reported window: an empty track, never a full one. */}
        {window ? (
          <span
            className="absolute inset-y-0 left-0 rounded-full bg-foreground/70"
            style={{ width: `${Math.min(100, (observed / window) * 100)}%` }}
          />
        ) : null}
      </div>
    </div>
  );
}

const HATCH =
  'bg-[repeating-linear-gradient(45deg,transparent_0_3px,rgb(148_163_184/0.6)_3px_5px)]';

function TrackHeader({ name, value }: { name: string; value: string }) {
  return (
    <p className="flex flex-wrap justify-between gap-x-2 text-[12px] text-muted">
      <span>{name}</span>
      <span className="tabular-nums">{value}</span>
    </p>
  );
}

/** What the track says when there is no ledger: reading, failed, or nothing to read. */
function trackState(composition: LoadedComposition | null): TranslationKey {
  if (composition?.loading) return 'contextRequest.loading';
  if (composition?.error) return 'contextRequest.error';
  return 'dashboard.window.noRecorded';
}

/**
 * A ledger whose every part is 0: no bar, but the sentence the Context browser
 * gives the same ledger, and the parts nothing measured.
 */
function EmptyLedger({ ledger, observed }: { ledger: RequestLedger; observed: number }) {
  const { t } = useLocale();
  return (
    <div className="mt-2">
      <TrackHeader
        name={t('dashboard.window.recordedTrack')}
        value={t('dashboard.window.estimate', {
          estimate: formatTokens(0),
          observed: formatTokens(observed),
        })}
      />
      {ledger.prefixMeasured ? null : (
        <ul className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[12px] text-muted">
          <NotMeasured ledger={ledger} />
        </ul>
      )}
    </div>
  );
}

function RecordedTrack({
  composition,
  observed,
}: {
  /** Null when the request has no stored event to read it at. */
  composition: LoadedComposition | null;
  observed: number;
}) {
  const { t } = useLocale();
  const ledger = composition?.value ? requestLedger(composition.value) : null;
  const coverage = ledger ? coverageOf(ledger.parts, observed) : null;
  if (ledger && !coverage) return <EmptyLedger ledger={ledger} observed={observed} />;
  if (!ledger || !coverage) {
    return (
      <div className="mt-2">
        <TrackHeader
          name={t('dashboard.window.recordedTrack')}
          value={t(trackState(composition))}
        />
      </div>
    );
  }
  const uncovered = coverage.uncoveredPct > 0;
  const summary = t(coverage.exceeds ? 'dashboard.window.exceeds' : 'dashboard.window.estimate', {
    estimate: formatTokens(coverage.estimate),
    observed: formatTokens(observed),
  });
  return (
    <div className="mt-2">
      <TrackHeader
        name={t('dashboard.window.recordedTrack')}
        value={coverage.exceeds ? '' : summary}
      />
      <div
        role="img"
        aria-label={`${t('dashboard.window.recordedTrack')}: ${summary}`}
        className="mt-0.5 flex h-2.5 overflow-hidden rounded-full bg-surface-muted"
      >
        {coverage.parts.map((part) => (
          <span
            key={part.key}
            className={`h-full ${swatchOf(part.key).bg}`}
            style={{ width: `${part.widthPct}%` }}
          />
        ))}
        {uncovered ? (
          <span className={`h-full ${HATCH}`} style={{ width: `${coverage.uncoveredPct}%` }} />
        ) : null}
      </div>
      {coverage.exceeds ? <p className="mt-0.5 text-[12px] text-muted">{summary}</p> : null}
      <ul className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[12px] text-muted">
        {coverage.parts.map((part) => (
          <li key={part.key} className="flex items-center gap-1">
            <span
              aria-hidden="true"
              className={`h-2 w-2 shrink-0 rounded-full ${swatchOf(part.key).bg}`}
            />
            {t(labelOf(part.key))}
            <span className="tabular-nums text-foreground">
              {formatTokenEstimate(part.tokens)}
              <span className="ml-1 text-muted">{shareText(part.tokens, coverage.estimate)}</span>
            </span>
          </li>
        ))}
        {uncovered ? (
          <li
            className="flex items-center gap-1"
            title={t(
              ledger.prefixMeasured
                ? 'dashboard.window.uncoveredMeasured'
                : 'dashboard.window.uncovered',
            )}
          >
            <span aria-hidden="true" className={`h-2 w-3 shrink-0 rounded-sm ${HATCH}`} />
            <span className={TERM_CLASS}>{t('dashboard.window.uncoveredShort')}</span>
          </li>
        ) : null}
        <NotMeasured ledger={ledger} />
      </ul>
    </div>
  );
}

/** The parts every request carries that nothing measured for it: named, without a size. */
function NotMeasured({ ledger }: { ledger: RequestLedger }) {
  const { t } = useLocale();
  if (ledger.prefixMeasured) return null;
  return (
    <>
      {['system_prompt', 'tool_schemas'].map((key) => (
        <li key={key} className="flex items-center gap-1" title={t('dashboard.notRecordedTip')}>
          <span
            aria-hidden="true"
            className="h-2 w-2 shrink-0 rounded-full border border-dashed border-muted"
          />
          {t(labelOf(key))}
          <span className={TERM_CLASS}>{t('dashboard.notRecorded')}</span>
        </li>
      ))}
    </>
  );
}
