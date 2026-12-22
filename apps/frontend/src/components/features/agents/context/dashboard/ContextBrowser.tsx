'use client';

// Context Browser: what the selected request carried, category by category.
// Adapted from bowenliang123/dsh-context `src/client/components/browser.tsx`
// (Apache-2.0, commit 32982aa6aa2c70fbda6b81281de98a72ea625001): an accordion of
// categories with item counts, tokens and shares, their change since the
// previous step or turn, previous/next navigation, search and the item rows.
// Here the items are the platform's reconstruction from stored events
// (`…/thread/context/requests/{id}`): estimates. Its totals, bar and rows are the request's
// ledger (`requestLedger`), which the window card draws too. A change is
// counted only by item identity (the stored event, a turn's prompt). It
// follows the trend's selection; a reply for another request or conversation
// is dropped (`useComposition`).

import { useState } from 'react';
import { useLocale } from '@/components/providers';
import type { CompositionEntryApi, ContextPointApi, RequestCompositionApi } from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';
import type { Translator } from '@/lib/i18n/translate';
import type { CardNote } from '../CardInfo';
import type { OpenPoint, OpenTurn } from '../ContextSections';
import {
  BoundaryNote,
  EntryControls,
  EntryRow,
  Excluded,
  NativeSection,
  Note,
  ProviderInput,
} from '../RequestComposition';
import { filterEntries, type EntryOrder } from '../requestPresent';
import { useLateContent } from '../lateContent';
import { DashCard, Toggle, shareText } from './DashCard';
import { labelOf, swatchOf } from './palette';
import { PrefixRows } from './PrefixRows';
import { requestLedger, type LedgerCategory } from './requestLedger';
import { useComposition, type CompositionCache, type LoadedComposition } from './useComposition';

type Base = 'step' | 'turn';

export function itemKey(entry: CompositionEntryApi): string {
  return entry.event_id !== null ? `e${entry.event_id}` : `p${entry.job_id}`;
}

/** The point a delta compares with: the previous request, or the previous turn's last. */
export function basePoint(
  points: ContextPointApi[],
  point: ContextPointApi,
  base: Base,
): ContextPointApi | null {
  const at = points.findIndex((p) => p.index === point.index);
  if (at <= 0) return null;
  if (base === 'step') return points[at - 1];
  for (let i = at - 1; i >= 0; i -= 1) if (points[i].turn_no < point.turn_no) return points[i];
  return null;
}

/** What was read for the request asked for, never the one before it. */
function readValue(loaded: LoadedComposition): RequestCompositionApi | null {
  return loaded.loading ? null : loaded.value;
}

export function ContextBrowser({
  jobId,
  compositions,
  current,
  points,
  selected,
  onSelect,
  onOpenPoint,
  onOpenTurn,
}: {
  jobId: string;
  /** The dashboard's compositions, which the compared request is read into. */
  compositions: CompositionCache;
  /** The selected request's composition, as the dashboard read it. */
  current: LoadedComposition;
  points: ContextPointApi[];
  selected: number | null;
  onSelect: (index: number) => void;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t, locale } = useLocale();
  const [base, setBase] = useState<Base>('step');
  const late = useLateContent<HTMLDivElement>(current.value !== null);
  const point = points.find((p) => p.index === selected) ?? points.at(-1) ?? null;
  // While the selected request is read, the one before it stays, under its own name.
  const shown = (current.loading && current.value?.request) || point;
  const previous = shown ? basePoint(points, shown, base) : null;
  const before = useComposition(jobId, compositions, previous);
  const at = point ? points.findIndex((p) => p.index === point.index) : -1;
  const nav = (
    <BrowserNav
      base={base}
      onBase={setBase}
      onStep={(step) => onSelect(points[at + step].index)}
      canPrevious={at > 0}
      canNext={at >= 0 && at < points.length - 1}
    />
  );
  if (!point || !shown) {
    return (
      <DashCard title={t('dashboard.browser.title')}>
        <Note>{t('context.empty')}</Note>
      </DashCard>
    );
  }
  const composition = current.value;
  const title = t('dashboard.browser.request', {
    index: (shown.index + 1).toLocaleString(locale),
    turn: shown.turn_no,
  });
  return (
    <DashCard title={t('dashboard.browser.title')} notes={browserNotes(composition, t)} aside={nav}>
      <p className="text-xs font-medium text-foreground">{title}</p>
      {current.loading && !composition ? <Note>{t('contextRequest.loading')}</Note> : null}
      {current.error ? <Note>{t('contextRequest.error')}</Note> : null}
      {point.event_id === null ? <Note>{t('contextRequest.noEvent')}</Note> : null}
      {composition ? (
        <div ref={late}>
          <Carried
            composition={composition}
            base={readValue(before)}
            jobId={jobId}
            onOpenPoint={onOpenPoint}
            onOpenTurn={onOpenTurn}
          />
        </div>
      ) : null}
    </DashCard>
  );
}

/** The card's notes: what its strip and rows are, and what they leave out. */
function browserNotes(composition: RequestCompositionApi | null, t: Translator): CardNote[] {
  const notes: CardNote[] = [{ term: 'DNA', text: t('dashboard.browser.dnaTip') }];
  if (!composition) return notes;
  const { prefix, reconstructed } = composition;
  const both = `${t('dashboard.cat.system_prompt')}, ${t('dashboard.cat.tool_schemas')}`;
  notes.push({
    term: both,
    text: t(prefix ? 'dashboard.browser.prefix.measuredTip' : 'dashboard.notRecordedTip'),
  });
  if (prefix && prefix.other_prefixes > 0) {
    notes.push({ text: t('dashboard.browser.prefix.others', { count: prefix.other_prefixes }) });
  }
  if (reconstructed.boundary?.may_preserve_recent) {
    notes.push({ text: t('contextRequest.reconstructed.preserve') });
  }
  return notes;
}

/** The selected request's ledger, as one bar, its DNA and the accordion. */
function Carried({
  composition,
  base,
  jobId,
  onOpenPoint,
  onOpenTurn,
}: {
  composition: RequestCompositionApi;
  /** The compared request's composition, once read. */
  base: RequestCompositionApi | null;
  jobId: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t } = useLocale();
  const [open, setOpen] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [order, setOrder] = useState<EntryOrder>('largest');
  const rebuilt = composition.reconstructed;
  const ledger = requestLedger(composition);
  const baseCategories = base ? requestLedger(base).categories : null;
  const baseEntries = base?.reconstructed.entries ?? null;
  const baseKeys = baseEntries ? new Set(baseEntries.map(itemKey)) : null;
  return (
    <>
      <p className="mt-1 text-[12px] text-secondary">
        {t('dashboard.window.parts')}{' '}
        <span className="font-medium tabular-nums text-foreground">
          {formatTokens(ledger.estimate)}
        </span>
      </p>
      <div
        role="img"
        aria-label={t('dashboard.browser.bar')}
        className="mt-1 flex h-2.5 overflow-hidden rounded-full bg-surface-muted"
      >
        {ledger.parts.map((part) => (
          <span
            key={part.key}
            className={`h-full ${swatchOf(part.key).bg}`}
            style={{ width: `${(part.tokens / Math.max(1, ledger.estimate)) * 100}%` }}
          />
        ))}
      </div>
      <DnaStrip entries={rebuilt.entries} />
      <ul className="mt-2 divide-y divide-border rounded-lg border border-border text-xs">
        {ledger.categories.map((category) => (
          <CategoryRow
            key={category.key}
            category={category}
            entries={rebuilt.entries}
            total={ledger.estimate}
            baseCategory={
              baseCategories
                ? (baseCategories.find((known) => known.key === category.key) ?? null)
                : undefined
            }
            baseKeys={baseKeys}
            expanded={open === category.key}
            onToggle={() => setOpen(open === category.key ? null : category.key)}
            query={query}
            onQuery={setQuery}
            order={order}
            onOrder={setOrder}
            jobId={jobId}
            onOpenPoint={onOpenPoint}
            onOpenTurn={onOpenTurn}
          />
        ))}
        <PrefixRows prefix={composition.prefix} total={ledger.estimate} />
      </ul>
      <BoundaryNote rebuilt={rebuilt} />
      {/* Where the numbers come from, and what was left out: on request. */}
      <details className="mt-2 text-xs">
        <summary className="ui-focus-ring cursor-pointer rounded text-secondary [@media(pointer:coarse)]:min-h-11">
          {t('dashboard.browser.sources')}
        </summary>
        <ProviderInput request={composition.request} />
        <Note>{t('contextRequest.reconstructed.note')}</Note>
        {rebuilt.entries_omitted > 0 ? (
          <Note>{t('contextRequest.native.omitted', { count: rebuilt.entries_omitted })}</Note>
        ) : null}
        <Excluded rebuilt={rebuilt} />
        <NativeSection composition={composition} />
      </details>
    </>
  );
}

function BrowserNav({
  base,
  onBase,
  onStep,
  canPrevious,
  canNext,
}: {
  base: Base;
  onBase: (base: Base) => void;
  onStep: (step: 1 | -1) => void;
  canPrevious: boolean;
  canNext: boolean;
}) {
  const { t } = useLocale();
  const button =
    'ui-focus-ring rounded px-1.5 text-sm disabled:opacity-40 [@media(pointer:coarse)]:min-h-11';
  return (
    <div className="flex items-center gap-1.5">
      <Toggle
        label={t('dashboard.browser.base')}
        value={base}
        onChange={onBase}
        options={[
          { value: 'step', label: t('dashboard.trend.step') },
          { value: 'turn', label: t('dashboard.trend.turn') },
        ]}
      />
      <button
        type="button"
        aria-label={t('dashboard.browser.previous')}
        disabled={!canPrevious}
        onClick={() => onStep(-1)}
        className={button}
      >
        ‹
      </button>
      <button
        type="button"
        aria-label={t('dashboard.browser.next')}
        disabled={!canNext}
        onClick={() => onStep(1)}
        className={button}
      >
        ›
      </button>
    </div>
  );
}

function Change({ value, text }: { value: number | null; text: (value: number) => string }) {
  if (!value) return null;
  const sign = value > 0 ? '+' : '';
  return (
    <span className={`ml-1 ${value > 0 ? 'text-status-success' : 'text-status-error'}`}>
      {`${sign}${text(value)}`}
    </span>
  );
}

/** A category's item count and its change; none for text the platform added and did not store. */
function ItemCount({ category, delta }: { category: LedgerCategory; delta: number | null }) {
  const { locale } = useLocale();
  if (category.entries === 0 && category.platform > 0) return null;
  return (
    <span className="tabular-nums text-foreground">
      {category.entries.toLocaleString(locale)}
      <Change value={delta} text={String} />
    </span>
  );
}

function CategoryRow({
  category,
  entries,
  total,
  baseCategory,
  baseKeys,
  expanded,
  onToggle,
  query,
  onQuery,
  order,
  onOrder,
  jobId,
  onOpenPoint,
  onOpenTurn,
}: {
  category: LedgerCategory;
  entries: CompositionEntryApi[];
  total: number;
  /** The compared request's same category: null when it had none, undefined until read. */
  baseCategory: LedgerCategory | null | undefined;
  baseKeys: ReadonlySet<string> | null;
  expanded: boolean;
  onToggle: () => void;
  query: string;
  onQuery: (query: string) => void;
  order: EntryOrder;
  onOrder: (order: EntryOrder) => void;
  jobId: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t } = useLocale();
  const own = entries.filter((entry) => entry.category === category.key);
  const compared = baseCategory !== undefined;
  const countDelta = compared ? category.entries - (baseCategory?.entries ?? 0) : null;
  const tokenDelta = compared ? category.tokens - (baseCategory?.tokens ?? 0) : null;
  const isNew = (entry: CompositionEntryApi) => baseKeys !== null && !baseKeys.has(itemKey(entry));
  const added = own.filter(isNew).length;
  const shown = expanded ? filterEntries(entries, category.key, query, order) : [];
  return (
    <li>
      <button
        type="button"
        aria-expanded={expanded}
        onClick={onToggle}
        className="ui-focus-ring flex w-full items-center justify-between gap-2 px-2 py-1.5 text-left [@media(pointer:coarse)]:min-h-11"
      >
        <span className="flex min-w-0 items-center gap-1.5">
          <span aria-hidden="true" className="text-muted">
            {expanded ? '▾' : '▸'}
          </span>
          <span
            aria-hidden="true"
            className={`h-2 w-2 shrink-0 rounded-full ${swatchOf(category.key).bg}`}
          />
          <span className="truncate text-foreground">{t(labelOf(category.key))}</span>
          <ItemCount category={category} delta={countDelta} />
        </span>
        <span className="shrink-0 tabular-nums text-foreground">
          {formatTokens(category.tokens)}
          <Change value={tokenDelta} text={formatTokens} />
          {category.truncated_entries > 0 ? (
            <span className="ml-1 text-muted">
              {`${category.truncated_entries} ${t('contextRequest.entry.clipped')}`}
            </span>
          ) : null}
          <span className="ml-1.5">{shareText(category.tokens, total)}</span>
        </span>
      </button>
      {expanded ? (
        <div className="border-t border-border px-2 pb-2">
          {category.entries > 0 ? (
            <EntryControls query={query} onQuery={onQuery} order={order} onOrder={onOrder} />
          ) : null}
          {category.platform > 0 ? (
            <p className="mt-1 text-[12px] text-muted">
              {t('dashboard.browser.platform', {
                tokens: formatTokens(category.platform),
              })}
            </p>
          ) : null}
          {added > 0 ? (
            <p className="mt-1 text-[12px] text-muted">
              {t('dashboard.browser.added', { count: added })}
            </p>
          ) : null}
          {shown.length === 0 && category.entries > 0 ? (
            <p className="mt-1 text-[12px] text-secondary">{t('dashboard.browser.noMatch')}</p>
          ) : null}
          <ul className="mt-1 divide-y divide-border rounded border border-border empty:hidden">
            {shown.map((entry) => (
              <EntryRow
                key={itemKey(entry)}
                entry={entry}
                jobId={jobId}
                onOpenPoint={onOpenPoint}
                onOpenTurn={onOpenTurn}
                isNew={isNew(entry)}
              />
            ))}
          </ul>
        </div>
      ) : null}
    </li>
  );
}

/** The selected request's items in order, as one strip (its DNA). */
function DnaStrip({ entries }: { entries: CompositionEntryApi[] }) {
  const { t } = useLocale();
  const total = entries.reduce((sum, entry) => sum + entry.tokens, 0);
  if (total <= 0) return null;
  return (
    <div className="mt-1" title={t('dashboard.browser.dnaTip')}>
      <div
        role="img"
        aria-label={t('dashboard.browser.dna')}
        className="flex h-1.5 overflow-hidden rounded-full"
      >
        {entries.map((entry) => (
          <span
            key={itemKey(entry)}
            className={`h-full ${swatchOf(entry.category).bg}`}
            style={{ width: `${(entry.tokens / total) * 100}%` }}
          />
        ))}
      </div>
    </div>
  );
}
