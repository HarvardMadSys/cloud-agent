'use client';

// What the agent sees now: a request's input as the provider reported it (exact), over one bar of
// its parts (estimate), drawn to the reported window. A hatch marks the part of the input that no
// record explains, without a number, and the empty track is the room left. The browser lists every
// part. Layout adapted from bowenliang123/dsh-context `currentComposition.tsx` (Apache-2.0,
// commit 32982aa6aa2c70fbda6b81281de98a72ea625001). It shows the latest observed request, never a
// live one, or the one selected.

import { useLayoutEffect, useRef } from 'react';
import { flushSync } from 'react-dom';
import { useLocale } from '@/components/providers';
import { TERM_CLASS } from '@/components/ui/Term';
import type { ContextPointApi, LatestContextApi } from '@/lib/api/agents';
import { relativeTime } from '@/lib/api/usagePresent';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatTokens } from '@/lib/metricFormat';
import { Callout } from '@/components/ui/Callout';
import { Button } from '@/components/ui/Button';
import type { CardNote } from '../CardInfo';
import { useLateContent } from '../lateContent';
import { DashCard, shareText } from './DashCard';
import { HATCH, PALETTE } from '@/design/colors/context';
import { labelOf, partOf } from './palette';
import { PartsBar, barSpans, type BarPart, type BarSpan } from './PartsBar';
import { requestLedger, type RequestLedger } from './requestLedger';
import type { LoadedComposition } from './useComposition';
import { useWidth } from '@/lib/useWidth';

interface Coverage {
  parts: { key: string; tokens: number; widthPct: number }[];
  estimate: number;
  /** Hatched width, % of the bar: what no record explains. */
  uncoveredPct: number;
  /** Tokens the whole bar stands for. */
  scale: number;
  exceeds: boolean;
}

/**
 * The bar's geometry: the ledger's parts on the observed size, or on their own estimate when that
 * is larger or no size was reported. With a reported `window` larger than both, the bar stands for
 * the window, and what is left of it stays empty.
 */
export function coverageOf(
  parts: { key: string; tokens: number }[],
  observed: number | null,
  window: number | null = null,
): Coverage | null {
  const estimate = parts.reduce((sum, part) => sum + Math.max(0, part.tokens), 0);
  if (estimate <= 0) return null;
  const input = Math.max(estimate, observed ?? 0);
  const scale = Math.max(input, window ?? 0);
  return {
    parts: parts
      .filter((part) => part.tokens > 0)
      .map((part) => ({ ...part, widthPct: (part.tokens / scale) * 100 })),
    estimate,
    uncoveredPct: ((input - estimate) / scale) * 100,
    scale,
    exceeds: observed !== null && estimate > observed,
  };
}

/** From this share of a reported window, the latest request's card warns of a compaction. */
const COMPACTION_WARNING_SHARE = 0.7;

interface Reading {
  point: ContextPointApi;
  /** The latest request and what came after it; null for an earlier request. */
  latest: LatestContextApi | null;
  /** The window the CLI reported with the request; null when it reported none. */
  window: number | null;
  /** Of `window`, the share in use once it is near full; null otherwise. */
  nearFull: string | null;
  ledger: RequestLedger | null;
  coverage: Coverage | null;
  /** The request `ledger` is of: the one before `point` while `point`'s is read. */
  partsOf: ContextPointApi;
}

function windowOf({ context_window }: ContextPointApi): number | null {
  return context_window && context_window > 0 ? context_window : null;
}

function readingOf(
  point: ContextPointApi,
  latest: LatestContextApi | null,
  composition: LoadedComposition,
): Reading {
  const own = latest?.point.index === point.index ? latest : null;
  const window = windowOf(point);
  const share = window && own && !own.compacted_after ? (point.prompt_tokens ?? 0) / window : 0;
  const read = composition.value;
  const ledger = read ? requestLedger(read) : null;
  const partsOf = read && composition.loading ? read.request : point;
  return {
    point,
    latest: own,
    window,
    nearFull: share >= COMPACTION_WARNING_SHARE ? `${Math.round(Math.min(1, share) * 100)}%` : null,
    ledger,
    coverage: ledger ? coverageOf(ledger.parts, partsOf.prompt_tokens, windowOf(partsOf)) : null,
    partsOf,
  };
}

function windowNotes(reading: Reading, t: Translator): CardNote[] {
  const { point, latest, window, nearFull, ledger, coverage, partsOf } = reading;
  const notes: CardNote[] = [
    { text: t('dashboard.window.observedNote') },
    { text: t('context.liveDetail') },
  ];
  if (point.prompt_tokens === null) notes.push({ text: t('dashboard.window.noSize') });
  else if (!window) notes.push({ text: t('dashboard.window.noWindow') });
  if (coverage) {
    notes.push({
      term: t('dashboard.window.parts'),
      text: t(partsKey(coverage, partsOf), {
        estimate: formatTokens(coverage.estimate),
        observed: formatTokens(partsOf.prompt_tokens),
      }),
    });
  }
  if (coverage && coverage.uncoveredPct > 0) {
    notes.push({ term: t('dashboard.window.uncoveredShort'), text: t(uncoveredKey(ledger)) });
  }
  if (ledger && !ledger.prefixMeasured) {
    notes.push({ term: t('dashboard.notRecorded'), text: t('dashboard.notRecordedTip') });
  }
  if (nearFull) notes.push({ text: t('dashboard.window.nearFull', { pct: nearFull }) });
  if (latest?.compacted_after) notes.push({ text: t('context.compactedAfter') });
  else if (latest) {
    notes.push({ term: t('dashboard.window.nextLead'), text: t('dashboard.window.next') });
  }
  return notes;
}

function partsKey(coverage: Coverage, partsOf: ContextPointApi): TranslationKey {
  if (partsOf.prompt_tokens === null) return 'dashboard.window.estimateAlone';
  return coverage.exceeds ? 'dashboard.window.exceeds' : 'dashboard.window.estimate';
}

function uncoveredKey(ledger: RequestLedger | null): TranslationKey {
  return ledger?.prefixMeasured
    ? 'dashboard.window.uncoveredMeasured'
    : 'dashboard.window.uncovered';
}

/** What the shown request is; one the agent compacted after is no longer what it sees. */
function titleKey(latest: LatestContextApi | null): TranslationKey {
  if (!latest) return 'dashboard.window.selected';
  return latest.compacted_after ? 'dashboard.window.beforeCompaction' : 'dashboard.window.latest';
}

export function WindowCard({
  point,
  latest,
  composition,
  nowMs,
  onSelect,
  onPart,
}: {
  point: ContextPointApi | null;
  latest: LatestContextApi | null;
  composition: LoadedComposition;
  nowMs: number;
  onSelect: (index: number) => void;
  /** Opens a part's items in the browser. */
  onPart: (key: string) => void;
}) {
  const { t, locale } = useLocale();
  const title = useRef<HTMLHeadingElement>(null);
  if (!point) {
    return (
      <DashCard first title={t('dashboard.window.latest')}>
        <p className="text-xs text-secondary">{t('context.empty')}</p>
      </DashCard>
    );
  }
  const reading = readingOf(point, latest, composition);
  const meta = [
    reading.latest ? t('context.latestRequest') : null,
    t('context.compactionTurn', { turn: point.turn_no }),
    point.at ? relativeTime(point.at, nowMs, locale) : null,
    point.model,
  ];
  return (
    <DashCard
      first
      titleRef={title}
      title={t(titleKey(reading.latest))}
      notes={windowNotes(reading, t)}
      aside={
        <span className="flex flex-wrap items-baseline gap-x-3 text-[13px] text-secondary">
          {!reading.latest && latest ? (
            <Button
              look="link"
              onClick={() => {
                // The button goes, and the card's title says what is shown now.
                flushSync(() => onSelect(latest.point.index));
                title.current?.focus({ preventScroll: true });
              }}
              className="ui-focus-ring rounded [@media(pointer:coarse)]:min-h-11"
            >
              {t('dashboard.window.showLatest')}
            </Button>
          ) : null}
          <span>{meta.filter(Boolean).join(' · ')}</span>
        </span>
      }
    >
      <Observed observed={point.prompt_tokens} window={reading.window} />
      <Parts reading={reading} state={trackState(composition)} onPart={onPart} />
      <Caption reading={reading} />
    </DashCard>
  );
}

function Observed({ observed, window }: { observed: number | null; window: number | null }) {
  const { t } = useLocale();
  const unit = t('dashboard.window.tokens');
  const aside = 'text-[13px] leading-5 tabular-nums text-secondary';
  if (observed === null) {
    return (
      <p className={HEADLINE}>
        <span className="text-[1.375rem] font-semibold leading-[3rem] tracking-[-0.02em] text-foreground">
          {t('context.sizeNotReported')}
        </span>
        <span className={aside}>
          {window
            ? t('context.reportedWindow', { window: formatTokens(window) })
            : t('contextInsights.windowNotReported')}
        </span>
      </p>
    );
  }
  return (
    <div className={HEADLINE}>
      <p className="tabular-nums text-foreground" title={t('dashboard.window.observedNote')}>
        <b className="mr-2 text-[2.75rem] font-semibold leading-[3rem] tracking-[-0.04em]">
          {formatTokens(observed)}
        </b>{' '}
        <span className="text-[15px] text-secondary">
          {window ? `/ ${formatTokens(window)} ${unit}` : unit}
        </span>
      </p>
      <p className={`flex items-baseline gap-x-2.5 ${aside}`}>
        {window ? (
          <span className="text-[1.375rem] font-semibold leading-7 tracking-[-0.02em] text-foreground">
            {`${Math.min(100, (observed / window) * 100).toFixed(1)}%`}
          </span>
        ) : null}
        <span>
          {window
            ? t('dashboard.window.free', { free: formatTokens(Math.max(0, window - observed)) })
            : t('contextInsights.windowNotReported')}
        </span>
      </p>
    </div>
  );
}

const HEADLINE = 'flex flex-wrap items-baseline justify-between gap-x-6';

function Caption({ reading }: { reading: Reading }) {
  const { t } = useLocale();
  if (reading.nearFull) {
    return (
      <Callout as="p" className="mt-3 text-[13px]">
        {t('dashboard.window.nearFullShort', { pct: reading.nearFull })}
      </Callout>
    );
  }
  if (!reading.latest?.compacted_after) return null;
  return <p className="mt-3 text-[13px] text-secondary">{t('dashboard.window.compactedShort')}</p>;
}

/** What stands for the parts when there is no ledger: reading, failed, or nothing to read. */
function trackState({ loading, error }: LoadedComposition): TranslationKey {
  if (loading) return 'contextRequest.loading';
  if (error) return 'contextRequest.error';
  return 'dashboard.window.noRecorded';
}

/** The key of the hatched part, which is no category. */
const REST = 'rest';
/** The bar's order: each category always at its own place among the others. */
const BAR_ORDER = [
  'system_prompt',
  'tool_schemas',
  'summary',
  'inject',
  'skill',
  'user',
  'assistant',
  'reasoning',
  'tool_calls',
  'tool_results',
  'other',
];
/** The shortest segment drawn, in pixels. */
const SEGMENT_LEAST = 5;
/** The key under the bar names this many of the largest parts, from this share up. */
const KEY_MOST = 5;
const KEY_SHARE_LEAST = 0.05;

/** From this width up the key keeps to one line, in pixels. */
const KEY_LINE_FROM = 640;

/**
 * Leaves out the smallest parts a line of the key has no room for, so that nothing under it moves
 * from one request to the next.
 */
function keepToOneLine(list: HTMLElement | null) {
  if (!list) return;
  const parts = [...list.querySelectorAll<HTMLElement>('[data-part-row]')];
  for (const part of parts) part.hidden = false;
  if (list.clientWidth < KEY_LINE_FROM) return;
  const first = list.children[0] as HTMLElement;
  const wraps = () => {
    const last = [...(list.children as HTMLCollectionOf<HTMLElement>)].findLast((c) => !c.hidden)!;
    return last.offsetTop >= first.offsetTop + first.offsetHeight;
  };
  for (const part of parts.reverse()) {
    if (!wraps()) return;
    // Hiding the part in focus would drop the focus to the page.
    part.hidden = !part.contains(document.activeElement);
  }
}

/** Every category's place in the bar, taken or not, so that a segment grows and closes in it. */
function heroSpans(coverage: Coverage | null, width: number): BarSpan[] {
  if (!coverage) return [];
  const tokens = new Map<string, number>();
  for (const part of coverage.parts) {
    const key = partOf(part.key);
    tokens.set(key, (tokens.get(key) ?? 0) + part.tokens);
  }
  const parts: BarPart[] = BAR_ORDER.map((key) => ({
    key,
    bg: PALETTE[key].bg,
    value: tokens.get(key) ?? 0,
  }));
  const rest = (coverage.uncoveredPct / 100) * coverage.scale;
  parts.push({ key: REST, bg: '', value: rest, hatched: true });
  return barSpans(parts, coverage.scale, (SEGMENT_LEAST / width) * 100);
}

function Parts({
  reading,
  state,
  onPart,
}: {
  reading: Reading;
  state: TranslationKey;
  onPart: (key: string) => void;
}) {
  const { t, locale } = useLocale();
  const { ledger, coverage, point, partsOf } = reading;
  const ref = useRef<HTMLDivElement>(null);
  const width = useWidth(ref) || 960;
  const late = useLateContent<HTMLDivElement>(Boolean(ledger));
  const list = useRef<HTMLUListElement>(null);
  // On every render: another request has other parts, and a resize draws the card again.
  useLayoutEffect(() => keepToOneLine(list.current));
  const reads = state === 'contextRequest.loading';
  if (!ledger) {
    return (
      <div ref={ref}>
        {/* The bar's own place, so that nothing moves when it comes. */}
        {reads ? <div className="mt-3 h-8 rounded-lg bg-surface-hover" /> : null}
        <p className="mt-3 text-[13px] text-secondary">{t(state)}</p>
      </div>
    );
  }
  const estimate = formatTokens(coverage?.estimate ?? 0);
  let name = t('dashboard.window.parts');
  if (partsOf.span_id !== point.span_id) {
    const index = (partsOf.index + 1).toLocaleString(locale);
    name = t('dashboard.window.partsOf', { index, turn: partsOf.turn_no });
  }
  const spans = heroSpans(coverage, width);
  return (
    <div ref={ref}>
      <div ref={late}>
        {coverage ? (
          <div role="img" aria-label={`${name} ${estimate}`} className="mt-3">
            <PartsBar
              spans={spans}
              className="h-8"
              radius={8}
              onPick={(key) => key !== REST && onPart(key)}
            />
          </div>
        ) : null}
        <ul
          ref={list}
          className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] leading-6 text-secondary"
        >
          <li className="mr-1">
            {name} <span className="font-medium tabular-nums text-foreground">{estimate}</span>
          </li>
          {largestSpans(spans, coverage?.estimate ?? 0).map((span) => (
            <li key={span.key} data-part-row={span.key} className="-mx-1.5 rounded-md">
              <button
                type="button"
                onClick={() => onPart(span.key)}
                className="ui-focus-ring flex items-center gap-1.5 rounded-md px-1.5 [@media(pointer:coarse)]:min-h-11"
              >
                <span aria-hidden="true" className={`h-2.5 w-2.5 rounded-[3px] ${span.bg}`} />
                <span className="text-foreground">{t(labelOf(span.key))}</span>
                <span className="tabular-nums">
                  {shareText(span.value, coverage?.estimate ?? 0)}
                </span>
              </button>
            </li>
          ))}
          {coverage && coverage.uncoveredPct > 0 ? (
            <li title={t(uncoveredKey(ledger))} className="flex items-center gap-1.5">
              <span
                aria-hidden="true"
                className={`h-2.5 w-3.5 rounded-[3px] bg-surface-hover ${HATCH}`}
              />
              <span className={TERM_CLASS}>{t('dashboard.window.uncoveredShort')}</span>
            </li>
          ) : null}
        </ul>
      </div>
    </div>
  );
}

/** The parts the bar's key names, the largest first. The browser lists every one. */
function largestSpans(spans: readonly BarSpan[], estimate: number): BarSpan[] {
  return spans
    .filter((span) => span.key !== REST && span.value >= estimate * KEY_SHARE_LEAST)
    .filter((span) => span.value > 0)
    .sort((one, other) => other.value - one.value)
    .slice(0, KEY_MOST);
}
