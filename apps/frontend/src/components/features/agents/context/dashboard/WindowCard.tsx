'use client';

// What the agent sees now: the latest request's context, as one bar of its
// parts and a list of their sizes. Layout adapted from bowenliang123/dsh-context
// `currentComposition.tsx` (Apache-2.0, commit
// 32982aa6aa2c70fbda6b81281de98a72ea625001). Two kinds of number stay apart:
//
// 1. Observed (exact): the large number, the request's input as the provider
//    reported it, with its share of the window where the CLI reported one.
// 2. Estimated: the request's ledger (`requestLedger`), the same parts and
//    total the Context browser lists: the measured system prompt and tool
//    schemas, the platform's wrapping and the stored content, by category. A
//    chip gives the estimate's distance from the observed input. Where it
//    covers less, a hatch marks the part no record explains, without a number
//    or a category. A part nothing measured is named as not recorded.
//
// It is the latest *observed* request (or the one selected), never live, and
// says so beside its title. The longer notes are behind its (i): how the
// numbers are made, and what the next request sends if the conversation
// continues. Nothing records the next request itself. From 70% of a reported
// window it warns that the agent may then compact the conversation. A finished
// run can still get a follow-up, so both stay after it ends. For another
// request it offers the latest.

import type { ReactNode, RefObject } from 'react';
import { useLocale } from '@/components/providers';
import { TERM_CLASS } from '@/components/ui/Term';
import type { ContextPointApi, LatestContextApi } from '@/lib/api/agents';
import { relativeTime } from '@/components/features/settings/usagePresent';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatTokens } from '@/lib/metricFormat';
import type { CardNote } from '../CardInfo';
import { useLateContent } from '../lateContent';
import { DashCard, shareText } from './DashCard';
import { HATCH, labelOf, swatchOf } from './palette';
import { requestLedger, type RequestLedger } from './requestLedger';
import type { LoadedComposition } from './useComposition';

interface Coverage {
  parts: { key: string; tokens: number; widthPct: number }[];
  estimate: number;
  /** Hatched width, % of the bar: what no record explains. */
  uncoveredPct: number;
  exceeds: boolean;
}

/** The bar's geometry: the ledger's parts on the observed size, or on a larger estimate. */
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

function readingOf(
  point: ContextPointApi,
  latest: LatestContextApi | null,
  composition: LoadedComposition,
): Reading {
  const own = latest?.point.index === point.index ? latest : null;
  const window = point.context_window && point.context_window > 0 ? point.context_window : null;
  const share = window && own && !own.compacted_after ? point.prompt_tokens / window : 0;
  // Null when the request has no stored event to read it at.
  const read = point.event_id === null ? null : composition.value;
  const ledger = read ? requestLedger(read) : null;
  const partsOf = read && composition.loading ? read.request : point;
  return {
    point,
    latest: own,
    window,
    nearFull: share >= COMPACTION_WARNING_SHARE ? `${Math.round(Math.min(1, share) * 100)}%` : null,
    ledger,
    coverage: ledger ? coverageOf(ledger.parts, partsOf.prompt_tokens) : null,
    partsOf,
  };
}

/** The card's notes: how its numbers are made, what they do not cover, and what follows. */
function windowNotes(reading: Reading, t: Translator): CardNote[] {
  const { latest, window, nearFull, ledger, coverage, partsOf } = reading;
  const notes: CardNote[] = [
    { text: t('dashboard.window.observedNote') },
    { text: t('context.liveDetail') },
  ];
  if (!window) notes.push({ text: t('dashboard.window.noWindow') });
  if (coverage) {
    notes.push({
      term: t('dashboard.window.parts'),
      text: t(coverage.exceeds ? 'dashboard.window.exceeds' : 'dashboard.window.estimate', {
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
  permissions,
  permissionsButton,
  point,
  latest,
  composition,
  nowMs,
  onSelect,
}: {
  /** Opens the task's tool permissions, from the tool schemas' row; absent with none to set. */
  permissions?: () => void;
  /** Where focus goes when that dialog closes: the button moves with its row. */
  permissionsButton?: RefObject<HTMLButtonElement>;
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
      <DashCard title={t('dashboard.window.latest')}>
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
      title={t(titleKey(reading.latest))}
      notes={windowNotes(reading, t)}
      aside={<span className="text-[12px] text-muted">{meta.filter(Boolean).join(' · ')}</span>}
    >
      <Observed observed={point.prompt_tokens} window={reading.window} />
      <Parts
        reading={reading}
        state={trackState(point.event_id === null ? null : composition)}
        schemasAction={
          reading.latest && permissions ? (
            <ToolPermissions onOpen={permissions} buttonRef={permissionsButton} />
          ) : null
        }
      />
      <Caption reading={reading} />
      {!reading.latest && latest && onSelect ? (
        <button
          type="button"
          onClick={() => onSelect(latest.point.index)}
          className="ui-focus-ring mt-2 rounded text-[12px] ui-link [@media(pointer:coarse)]:min-h-11"
        >
          {t('dashboard.window.showLatest')}
        </button>
      ) : null}
    </DashCard>
  );
}

/** The reported input, and its share of the window where the CLI reported one. */
function Observed({ observed, window }: { observed: number; window: number | null }) {
  const { t } = useLocale();
  const unit = t('dashboard.window.tokens');
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-3">
      <p className="tabular-nums text-foreground" title={t('dashboard.window.observedNote')}>
        <b className="text-[2rem] font-semibold leading-10 tracking-[-0.03em]">
          {formatTokens(observed)}
        </b>
        <span className="text-sm text-muted">
          {window ? ` / ${formatTokens(window)} ${unit}` : ` ${unit}`}
        </span>
        {window ? (
          <span className="ml-2 text-sm font-semibold">
            {`${Math.min(100, (observed / window) * 100).toFixed(1)}%`}
          </span>
        ) : null}
      </p>
      <span className="text-[12px] tabular-nums text-muted">
        {window
          ? t('dashboard.window.free', { free: formatTokens(Math.max(0, window - observed)) })
          : t('contextInsights.windowNotReported')}
      </span>
    </div>
  );
}

/** At most one short line under the parts; the card's notes have the whole of it. */
function Caption({ reading }: { reading: Reading }) {
  const { t } = useLocale();
  if (reading.nearFull) {
    return (
      <p className="mt-2 rounded-md border border-amber-300 bg-amber-50 px-2 py-1 text-[12px] text-amber-800 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-300">
        {t('dashboard.window.nearFullShort', { pct: reading.nearFull })}
      </p>
    );
  }
  if (!reading.latest?.compacted_after) return null;
  return <p className="mt-2 text-[12px] text-secondary">{t('dashboard.window.compactedShort')}</p>;
}

/**
 * Opens the task's per-tool Allow and Deny. The MCP relay leaves a denied tool
 * out of the list it gives the agent, and so its schema out of what is sent
 * once the agent has read that list again.
 */
function ToolPermissions({
  onOpen,
  buttonRef,
}: {
  onOpen: () => void;
  buttonRef?: RefObject<HTMLButtonElement>;
}) {
  const { t } = useLocale();
  return (
    <button
      ref={buttonRef}
      type="button"
      onClick={onOpen}
      className="ui-focus-ring rounded ui-link [@media(pointer:coarse)]:min-h-11"
    >
      {t('attach.mcpPermissions')}
    </button>
  );
}

/** What stands for the parts when there is no ledger: reading, failed, or nothing to read. */
function trackState(composition: LoadedComposition | null): TranslationKey {
  if (composition?.loading) return 'contextRequest.loading';
  if (composition?.error) return 'contextRequest.error';
  return 'dashboard.window.noRecorded';
}

/** The parts as one bar and a list; a ledger whose every part is 0 has no bar. */
function Parts({
  reading,
  state,
  schemasAction,
}: {
  reading: Reading;
  state: TranslationKey;
  /** The control on the tool schemas' row. */
  schemasAction: ReactNode;
}) {
  const { t, locale } = useLocale();
  const { ledger, coverage, point, partsOf } = reading;
  const late = useLateContent<HTMLDivElement>(Boolean(ledger));
  if (!ledger) return <p className="mt-2 text-[12px] text-secondary">{t(state)}</p>;
  const estimate = formatTokens(coverage?.estimate ?? 0);
  let name = t('dashboard.window.parts');
  if (partsOf.event_id !== point.event_id) {
    const index = (partsOf.index + 1).toLocaleString(locale);
    name = t('dashboard.window.partsOf', { index, turn: partsOf.turn_no });
  }
  const uncovered = coverage !== null && coverage.uncoveredPct > 0;
  return (
    <div ref={late} className="mt-2">
      <p className="flex flex-wrap items-center gap-x-2 text-[12px] text-secondary">
        {name} <span className="font-medium tabular-nums text-foreground">{estimate}</span>
      </p>
      {coverage ? (
        <div
          role="img"
          aria-label={`${name} ${estimate}`}
          className="mt-1 flex h-4 gap-px overflow-hidden rounded bg-surface-muted"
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
      ) : null}
      <ul className="mt-2 grid grid-cols-[repeat(auto-fill,minmax(min(100%,13rem),1fr))] gap-x-5 gap-y-1 text-xs">
        {coverage?.parts.map((part) => (
          <PartRow
            key={part.key}
            mark={`rounded-full ${swatchOf(part.key).bg}`}
            name={t(labelOf(part.key))}
            action={part.key === 'tool_schemas' ? schemasAction : null}
          >
            {formatTokens(part.tokens)}
            <span className="ml-1.5">{shareText(part.tokens, coverage.estimate)}</span>
          </PartRow>
        ))}
        {uncovered ? (
          <PartRow
            mark={`rounded-sm ${HATCH}`}
            name={t('dashboard.window.uncoveredShort')}
            tip={t(uncoveredKey(ledger))}
          />
        ) : null}
        {/* Every request carries these; nothing measured them: named, without a size. */}
        {!ledger.prefixMeasured &&
          ['system_prompt', 'tool_schemas'].map((key) => (
            <PartRow
              key={key}
              mark="rounded-full border border-dashed border-muted"
              name={t(labelOf(key))}
              action={key === 'tool_schemas' ? schemasAction : null}
            >
              <span className={`text-muted ${TERM_CLASS}`} title={t('dashboard.notRecordedTip')}>
                {t('dashboard.notRecorded')}
              </span>
            </PartRow>
          ))}
      </ul>
    </div>
  );
}

function PartRow({
  mark,
  name,
  tip,
  action,
  children,
}: {
  mark: string;
  name: string;
  /** What the name means, on hover; the card's notes say it too. */
  tip?: string;
  action?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <li className="flex items-baseline justify-between gap-2" title={tip}>
      <span className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
        <span className="flex min-w-0 items-baseline gap-1.5">
          <span aria-hidden="true" className={`h-2 w-2 shrink-0 ${mark}`} />
          <span className={tip ? `text-foreground ${TERM_CLASS}` : 'text-foreground'}>{name}</span>
        </span>
        {action}
      </span>
      {children ? <span className="shrink-0 tabular-nums text-foreground">{children}</span> : null}
    </li>
  );
}
