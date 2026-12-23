'use client';

// Every part of the selected request, the largest first: how many items it holds, what changed
// since the compared request, its size and its share. A part opens to its items. The smallest ones
// wait behind one line, but never one that nothing measured or that holds a control.

import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useLocale } from '@/components/providers';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import type { CompositionEntryApi, RequestCompositionApi } from '@/lib/api/agents';
import { GlideOnChange, glideAround } from '@/lib/glide';
import { formatTokens } from '@/lib/metricFormat';
import { motionAllowed } from '@/lib/motion';
import type { OpenPoint, OpenTurn } from '../ContextSections';
import { signedTokens } from '../contextPresent';
import { EntryControls, EntryRow } from '../RequestComposition';
import { filterEntries, type EntryOrder } from '../requestPresent';
import { shareText } from './DashCard';
import { itemKey } from './items';
import { labelOf, partOf, swatchOf } from './palette';
import { COLUMNS, PartRow } from './PartRow';
import { SystemPromptRow, ToolSchemasRow, type PermissionsLink } from './PrefixRows';
import { requestLedger, type LedgerCategory, type RequestLedger } from './requestLedger';

/** The largest parts are listed; with two or more smaller ones, a line opens the rest. */
const PARTS_FIRST = 6;

/** The part the reader has open, and how many times the bar asked for one. */
export interface OpenPart {
  key: string | null;
  asked: number;
}

export function PartsTable({
  composition,
  base,
  ledger,
  jobId,
  part,
  onPart,
  permissions,
  onOpenPoint,
  onOpenTurn,
}: {
  composition: RequestCompositionApi;
  /** The compared request; null when there is none, or until it is read. */
  base: RequestCompositionApi | null;
  ledger: RequestLedger;
  jobId: string;
  part: OpenPart;
  onPart: (key: string | null) => void;
  permissions?: PermissionsLink;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t } = useLocale();
  const list = useRef<HTMLUListElement>(null);
  const [all, setAll] = useState(false);
  const [query, setQuery] = useState('');
  const [order, setOrder] = useState<EntryOrder>('largest');
  // A part pressed in the bar is brought into view once its row is open. What was asked before this
  // table came has been answered.
  const answered = useRef(part.asked);
  useEffect(() => {
    if (part.asked === answered.current || !part.key) return;
    answered.current = part.asked;
    const row = list.current?.querySelector(`[data-part-row="${part.key}"]`);
    if (!row) return;
    row.scrollIntoView?.({ block: 'nearest', behavior: motionAllowed(row) ? 'smooth' : 'auto' });
    // Only what the bar asks for, not a row the reader opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [part.asked]);

  const { prefix, reconstructed } = composition;
  const compared = base ? requestLedger(base).categories : null;
  const baseKeys = base ? new Set(base.reconstructed.entries.map(itemKey)) : null;
  const largest = ledger.parts.reduce((most, one) => Math.max(most, one.tokens), 1);
  // The bar names a part; a row names its own category, of which a part can have more than one.
  const isOpen = (key: string) => part.key === key || part.key === partOf(key);
  const toggle = (key: string) => () => onPart(isOpen(key) ? null : key);
  const ahead = {
    prefix: prefix ?? null,
    before: base?.prefix ?? null,
    total: ledger.estimate,
    largest,
  };
  const rows: { key: string; tokens: number | null; stays?: boolean; row: ReactNode }[] = [
    ...ledger.categories.map((category) => ({
      key: category.key,
      tokens: category.tokens,
      row: (
        <CategoryRow
          key={category.key}
          category={category}
          entries={reconstructed.entries}
          total={ledger.estimate}
          largest={largest}
          baseCategory={
            compared ? (compared.find((known) => known.key === category.key) ?? null) : undefined
          }
          baseKeys={baseKeys}
          open={isOpen(category.key)}
          onToggle={toggle(category.key)}
          query={query}
          onQuery={setQuery}
          order={order}
          onOrder={setOrder}
          jobId={jobId}
          onOpenPoint={onOpenPoint}
          onOpenTurn={onOpenTurn}
        />
      ),
    })),
    {
      key: 'system_prompt',
      tokens: prefix?.system_tokens ?? null,
      row: (
        <SystemPromptRow
          key="system_prompt"
          {...ahead}
          open={isOpen('system_prompt')}
          onToggle={toggle('system_prompt')}
        />
      ),
    },
    {
      key: 'tool_schemas',
      tokens: prefix?.tool_tokens ?? null,
      stays: permissions !== undefined,
      row: (
        <ToolSchemasRow
          key="tool_schemas"
          {...ahead}
          open={isOpen('tool_schemas')}
          onToggle={toggle('tool_schemas')}
          permissions={permissions}
        />
      ),
    },
  ];
  // What nothing measured has no size to rank by, and stays last.
  rows.sort((a, b) => (b.tokens ?? -1) - (a.tokens ?? -1));
  const smaller = rows.slice(PARTS_FIRST).filter((row) => row.tokens !== null && !row.stays);
  const folds = smaller.length > 1;
  const small = folds ? smaller : [];
  const unfolded = all || small.some((row) => isOpen(row.key));
  const shown = unfolded ? rows : rows.filter((row) => !small.includes(row));
  const smallTokens = small.reduce((sum, row) => sum + (row.tokens ?? 0), 0);
  return (
    <>
      <div className={`${COLUMNS} text-[12px] leading-5 text-muted`} aria-hidden="true">
        <span className="col-span-2">{t('dashboard.browser.column.part')}</span>
        <span className="text-right">{t('dashboard.browser.column.change')}</span>
        <span className="text-right">{t('dashboard.browser.column.tokens')}</span>
        <span className="text-right">{t('dashboard.browser.column.share')}</span>
      </div>
      <GlideOnChange on={shown.map((row) => row.key).join()} target={list} />
      <ul ref={list} aria-label={t('dashboard.window.parts')} className="mt-0.5">
        {shown.map(({ row }) => row)}
      </ul>
      {folds ? (
        <button
          type="button"
          aria-expanded={unfolded}
          onClick={() => {
            glideAround(list.current);
            // An open part among the small ones closes with them.
            if (unfolded && small.some((row) => isOpen(row.key))) onPart(null);
            setAll(!unfolded);
          }}
          className={`ui-focus-ring -mx-2 min-h-9 w-[calc(100%+1rem)] rounded-md px-2 text-left text-[13px] text-secondary hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:min-h-11 ${COLUMNS}`}
        >
          <DisclosureChevron atEnd open={unfolded} className="text-muted" />
          <span className="truncate">
            {unfolded
              ? t('dashboard.browser.fewer')
              : t('dashboard.browser.smaller', { count: small.length })}
          </span>
          <span />
          <span className="text-right tabular-nums">
            {unfolded ? '' : formatTokens(smallTokens)}
          </span>
          <span className="text-right tabular-nums">
            {unfolded ? '' : shareText(smallTokens, ledger.estimate)}
          </span>
        </button>
      ) : null}
    </>
  );
}

function CategoryRow({
  category,
  entries,
  total,
  largest,
  baseCategory,
  baseKeys,
  open,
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
  largest: number;
  /** The compared request's same category: null when it had none, undefined until read. */
  baseCategory: LedgerCategory | null | undefined;
  baseKeys: ReadonlySet<string> | null;
  open: boolean;
  onToggle: () => void;
  query: string;
  onQuery: (query: string) => void;
  order: EntryOrder;
  onOrder: (order: EntryOrder) => void;
  jobId: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t, locale } = useLocale();
  const compared = baseCategory !== undefined;
  const countDelta = compared ? category.entries - (baseCategory?.entries ?? 0) : 0;
  const tokenDelta = compared ? category.tokens - (baseCategory?.tokens ?? 0) : 0;
  const isNew = (entry: CompositionEntryApi) => baseKeys !== null && !baseKeys.has(itemKey(entry));
  const shown = open ? filterEntries(entries, category.key, query, order) : [];
  // Text the platform added and did not store has a size and no items.
  const counted = category.entries > 0 || category.platform === 0;
  const plain = (count: number) => count.toLocaleString(locale);
  return (
    <PartRow
      part={partOf(category.key)}
      glideKey={category.key}
      bg={swatchOf(category.key).bg}
      name={t(labelOf(category.key))}
      detail={
        counted ? (
          <>
            {plain(category.entries)}
            {countDelta === 0 ? '' : ` ${signedTokens(countDelta, plain)}`}
          </>
        ) : undefined
      }
      change={tokenDelta === 0 ? null : signedTokens(tokenDelta, formatTokens)}
      tokens={formatTokens(category.tokens)}
      share={shareText(category.tokens, total)}
      length={category.tokens / largest}
      open={open}
      onToggle={onToggle}
    >
      {category.entries > 0 ? (
        <EntryControls query={query} onQuery={onQuery} order={order} onOrder={onOrder} />
      ) : null}
      <CategoryNotes
        category={category}
        added={entries.filter((entry) => entry.category === category.key && isNew(entry)).length}
        matched={shown.length > 0}
      />
      <ul className="mt-2 max-h-96 divide-y divide-border overflow-y-auto rounded-lg border border-border empty:hidden">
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
    </PartRow>
  );
}

/** What the open category's items leave unsaid. */
function CategoryNotes({
  category,
  added,
  matched,
}: {
  category: LedgerCategory;
  /** Its items that the compared request did not carry. */
  added: number;
  matched: boolean;
}) {
  const { t, locale } = useLocale();
  const { entries, platform, truncated_entries: clipped } = category;
  return (
    <div className="mt-2 space-y-1 text-[12px] text-secondary empty:hidden">
      {platform > 0 ? (
        <p>{t('dashboard.browser.platform', { tokens: formatTokens(platform) })}</p>
      ) : null}
      {added > 0 ? <p>{t('dashboard.browser.added', { count: added })}</p> : null}
      {clipped > 0 ? (
        <p>{t('dashboard.browser.clipped', { count: clipped.toLocaleString(locale) })}</p>
      ) : null}
      {!matched && entries > 0 ? <p>{t('dashboard.browser.noMatch')}</p> : null}
    </div>
  );
}
