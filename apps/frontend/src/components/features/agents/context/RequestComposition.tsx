'use client';

// Parts of the Context Browser (`dashboard/ContextBrowser.tsx`): the provider's input, the CLI's
// own account and the reconstructed items. None of it is called the live window.

import { DisclosedChange, Disclosing } from '@/components/ui/Disclosing';
import { Disclosure } from '@/components/ui/Disclosure';
import { useEffect, useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { SearchField } from '@/components/ui/SearchField';
import { ShowMore } from '@/components/ui/ShowMore';
import {
  getCarriedContent,
  type CarriedContentApi,
  type CompositionEntryApi,
  type ContextPointApi,
  type NativeSnapshotApi,
  type ReconstructedCompositionApi,
  type RequestCompositionApi,
} from '@/lib/api/agents';
import { CATEGORY_COLOR } from '@/design/colors/context';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatTokens } from '@/lib/metricFormat';
import { CardInfo } from './CardInfo';
import type { OpenPoint, OpenTurn } from './ContextSections';
import { ForkParentLink } from '../fork/ForkParent';
import {
  EXCLUDED_REASONS,
  barSegments,
  categoryLabel,
  type EntryOrder,
  nativeCategories,
  withPage,
  type BarSegment,
} from './requestPresent';
import { requestSize } from './requestSize';
import { labelOf } from './dashboard/palette';
import { CodeBox } from '@/components/ui/CodeBox';
import { Button } from '@/components/ui/Button';

export function Note({ children }: { children: React.ReactNode }) {
  return <p className="mt-2 text-xs text-secondary">{children}</p>;
}

function Bar({ segments, label }: { segments: BarSegment[]; label: string }) {
  const { t } = useLocale();
  if (segments.length === 0) return null;
  return (
    <div
      role="img"
      aria-label={label}
      className="mt-2 flex h-3 overflow-hidden rounded-full bg-surface-muted"
    >
      {segments.map((segment) => (
        <span
          key={segment.key}
          title={`${t(categoryLabel(segment.key))} ${formatTokens(segment.tokens)}`}
          className={CATEGORY_COLOR[segment.key] ?? CATEGORY_COLOR.other}
          style={{ width: `${segment.share * 100}%` }}
        />
      ))}
    </div>
  );
}

export function ProviderInput({ request }: { request: ContextPointApi }) {
  const { t } = useLocale();
  return (
    <div className="mt-2 rounded-lg border border-border px-3 py-2 text-xs">
      <p className="font-medium text-foreground">
        {t('contextRequest.provider')}: {requestSize(request.prompt_tokens, t)}
      </p>
      <p className="tabular-nums text-foreground">
        {t('contextRequest.providerDetail', {
          read: formatTokens(request.cache_read_tokens),
          write: formatTokens(request.cache_write_tokens),
          uncached: formatTokens(request.uncached_input_tokens),
        })}
      </p>
    </div>
  );
}

export function NativeSection({ composition }: { composition: RequestCompositionApi }) {
  const { t } = useLocale();
  const { native: snapshot, native_status: status, request, native_relation } = composition;
  const read = snapshot?.status === 'ok' ? snapshot : null;
  let body: React.ReactNode;
  if (read) body = <NativeSnapshot snapshot={read} />;
  else if (status === 'not_collected' || status === 'not_settled' || status === 'pending')
    body = <Note>{t(`contextRequest.native.${status}`)}</Note>;
  else if (status === 'not_offered')
    body = (
      <Note>{t('contextRequest.native.not_offered', { runtime: composition.runtime ?? '—' })}</Note>
    );
  else
    body = <Note>{t('contextRequest.native.failed', { status: snapshot?.status ?? status })}</Note>;
  return (
    <div className="mt-4">
      <div className="flex items-center gap-1">
        <h4 className="text-xs font-semibold text-foreground">{t('contextRequest.native')}</h4>
        {read ? (
          <CardInfo
            card={t('contextRequest.native')}
            notes={[{ text: readNote(t, read, request.turn_no, native_relation) }]}
          />
        ) : null}
      </div>
      {body}
    </div>
  );
}

/** When the read was made relative to this request; it is never live occupancy. */
function readNote(
  t: Translator,
  snapshot: NativeSnapshotApi,
  turn: number,
  relation: RequestCompositionApi['native_relation'],
): string {
  if (snapshot.token_basis === 'names_only') return t('contextRequest.native.namesOnly', { turn });
  const before = relation?.requests_before ?? 0;
  const read =
    before > 0
      ? t('contextRequest.native.turnStartLater', { turn, count: before })
      : t('contextRequest.native.turnStart', { turn });
  const compacted = relation?.compacted_since
    ? ` ${t('contextRequest.native.turnStartCompacted')}`
    : '';
  return `${read}${compacted} ${t('contextRequest.native.estimate')}`;
}

function NativeSnapshot({ snapshot }: { snapshot: NativeSnapshotApi }) {
  const { t } = useLocale();
  const { sized, hidden } = nativeCategories(snapshot);
  const namesOnly = snapshot.token_basis === 'names_only';
  const servers = (snapshot.mcp_servers ?? [])
    .map((server) => (server.status ? `${server.name} (${server.status})` : server.name))
    .join(', ');
  return (
    <>
      {namesOnly && servers ? (
        <Note>{t('contextRequest.native.mcpServers', { servers })}</Note>
      ) : null}
      {namesOnly ? null : <Bar segments={barSegments(sized)} label={t('contextRequest.native')} />}
      <ul className="mt-2 grid grid-cols-1 gap-x-4 gap-y-1 text-xs sm:grid-cols-2">
        {sized.map((category) => (
          <CategoryRow
            key={category.key}
            name={category.key}
            value={
              namesOnly
                ? t('contextRequest.native.named', { count: category.entries ?? 0 })
                : formatTokens(category.tokens)
            }
          />
        ))}
        {hidden.map((key) => (
          <li key={key} className="flex justify-between gap-2 text-secondary">
            <span>{t(categoryLabel(key))}</span>
            <span>{t('contextRequest.native.notExposed')}</span>
          </li>
        ))}
      </ul>
      <NativeEntries snapshot={snapshot} />
    </>
  );
}

function CategoryRow({ name, value }: { name: string; value: string }) {
  const { t } = useLocale();
  return (
    <li className="flex items-center justify-between gap-2">
      <span className="flex min-w-0 items-center gap-1.5 text-secondary">
        <span
          aria-hidden="true"
          className={`h-2 w-2 shrink-0 rounded-full ${CATEGORY_COLOR[name] ?? CATEGORY_COLOR.other}`}
        />
        {t(categoryLabel(name))}
      </span>
      <span className="tabular-nums text-foreground">{value}</span>
    </li>
  );
}

function NativeEntries({ snapshot }: { snapshot: NativeSnapshotApi }) {
  const { t } = useLocale();
  const entries = snapshot.entries ?? [];
  if (entries.length === 0) return null;
  return (
    <Disclosure
      className="mt-2 text-xs"
      summary={`${t('contextRequest.filter.all')} (${entries.length})`}
      summaryClassName="text-foreground"
    >
      <ul className="mt-1 max-h-80 divide-y divide-border overflow-y-auto rounded-lg border border-border">
        {entries.map((entry, index) => (
          <li key={`${entry.category}:${entry.label}:${index}`} className="px-2 py-1.5">
            <div className="flex items-baseline justify-between gap-2">
              <span className="min-w-0 truncate text-foreground" title={entry.label}>
                <span className="text-secondary">{t(categoryLabel(entry.category))} · </span>
                {entry.label}
                {entry.source ? <span className="text-secondary"> · {entry.source}</span> : null}
              </span>
              {entry.tokens === null ? null : (
                <span className="shrink-0 tabular-nums">{formatTokens(entry.tokens)}</span>
              )}
            </div>
            {entry.preview ? <p className="truncate text-secondary">{entry.preview}</p> : null}
          </li>
        ))}
      </ul>
      {snapshot.entries_omitted ? (
        <Note>{t('contextRequest.native.omitted', { count: snapshot.entries_omitted })}</Note>
      ) : null}
    </Disclosure>
  );
}

export function EntryControls({
  query,
  onQuery,
  order,
  onOrder,
}: {
  query: string;
  onQuery: (query: string) => void;
  order: EntryOrder;
  onOrder: (order: EntryOrder) => void;
}) {
  const { t } = useLocale();
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
      <SearchField
        size="sm"
        value={query}
        onChange={onQuery}
        label={t('contextRequest.search')}
        placeholder={t('contextRequest.searchPlaceholder')}
        className="w-full sm:w-56"
      />
      <SegmentedControl
        kind="pressed"
        size="sm"
        label={t('contextRequest.order')}
        items={(['largest', 'transcript'] as const).map((value) => ({
          value,
          label: t(`contextRequest.order.${value}`),
        }))}
        value={order}
        onChange={onOrder}
      />
    </div>
  );
}

export function BoundaryNote({ rebuilt }: { rebuilt: ReconstructedCompositionApi }) {
  const { t } = useLocale();
  const boundary = rebuilt.boundary;
  if (!boundary) return null;
  return <Note>{t('contextRequest.reconstructed.boundary', { turn: boundary.turn_no })}</Note>;
}

/** An item's name. A prompt goes by its run, and what else has no name by its category. */
export function entryLabel(
  { span_id, name, category, turn_no }: CompositionEntryApi,
  t: Translator,
) {
  if (span_id === null) return t('contextRequest.entry.prompt', { turn: turn_no });
  return name ?? t(labelOf(category));
}

export function EntryRow({
  entry,
  jobId,
  onOpenPoint,
  onOpenTurn,
  isNew = false,
}: {
  entry: CompositionEntryApi;
  jobId: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
  /** Not carried by the request it is compared with (by item identity). */
  isNew?: boolean;
}) {
  const { t } = useLocale();
  const label = entryLabel(entry, t);
  const category = t(labelOf(entry.category));
  return (
    <li className="px-2 py-1.5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="min-w-0 truncate text-foreground" title={label}>
          {label === category ? null : <span className="text-secondary">{category} · </span>}
          {label}
          <span className="text-muted">
            {' '}
            · {t('contextRequest.entry.turn', { turn: entry.turn_no })}
          </span>
          {entry.truncated ? (
            <span className="ml-1 rounded border border-border px-1 text-[12px] text-secondary">
              {t('contextRequest.entry.clipped')}
            </span>
          ) : null}
          {isNew ? (
            <span className="ml-1 rounded bg-accent-subtle px-1 text-[12px] text-accent">
              {t('dashboard.browser.new')}
            </span>
          ) : null}
        </span>
        <span className="shrink-0 tabular-nums">{formatTokens(entry.tokens)}</span>
      </div>
      <EntryText entry={entry} jobId={jobId} onOpenPoint={onOpenPoint} onOpenTurn={onOpenTurn} />
    </li>
  );
}

/** An item's first words, and the ways to the rest of it: its whole text, and its step. */
export function EntryText({
  entry,
  jobId,
  onOpenPoint,
  onOpenTurn,
}: {
  entry: CompositionEntryApi;
  jobId: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t } = useLocale();
  const [open, setOpen] = useState(false);
  const { job_id, turn_no, span_id: spanId, side } = entry;
  return (
    <Disclosing open={open}>
      <p className="truncate text-secondary">{entry.preview}</p>
      <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
        {spanId !== null ? (
          <Button
            look="link"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
            className="ui-focus-ring rounded [@media(pointer:coarse)]:min-h-11"
          >
            {t(open ? 'contextRequest.entry.hide' : 'contextRequest.entry.show')}
          </Button>
        ) : null}
        <Button
          look="link"
          onClick={() =>
            spanId === null
              ? onOpenTurn(job_id, turn_no)
              : onOpenPoint({ jobId: job_id, turnNo: turn_no, spanId })
          }
          className="ui-focus-ring rounded [@media(pointer:coarse)]:min-h-11"
        >
          {t(spanId === null ? 'context.openTurn' : 'context.openStep')}
        </Button>
      </div>
      {open && spanId !== null && side !== null ? (
        <div data-disclosure-body="">
          <EntryContent jobId={jobId} spanId={spanId} side={side} label={entryLabel(entry, t)} />
        </div>
      ) : null}
    </Disclosing>
  );
}

function EntryContent({
  jobId,
  spanId,
  side,
  label,
}: {
  jobId: string;
  spanId: string;
  side: NonNullable<CompositionEntryApi['side']>;
  label: string;
}) {
  const { t, locale } = useLocale();
  const [pages, setPages] = useState<CarriedContentApi[]>([]);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  // The last window read did not continue the text, so it was not joined.
  const [gap, setGap] = useState(false);
  // Only the newest read answers: the item is read again when the page refreshes with another of
  // the task's runs as its job.
  const reads = useRef(0);
  const last = pages.at(-1);
  const next = last ? last.next_offset : 0;
  const load = (offset: number) => {
    const read = ++reads.current;
    setLoading(true);
    setFailed(false);
    setGap(false);
    getCarriedContent(jobId, { spanId, side }, offset).then(
      (page) => {
        if (read !== reads.current) return;
        setLoading(false);
        if (!page) return setFailed(true);
        const joined = withPage(pages, page);
        if (joined === pages) setGap(true);
        else setPages(joined);
      },
      () => {
        if (read !== reads.current) return;
        setLoading(false);
        setFailed(true);
      },
    );
  };
  useEffect(() => {
    load(0);
    // One load per opened item; later windows load on request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, spanId, side]);
  if (failed) return <Note>{t('contextRequest.error')}</Note>;
  const text = pages.map((page) => page.text).join('');
  return (
    <div className="mt-1">
      <DisclosedChange on={pages.length} />
      <CodeBox label={label}>{text}</CodeBox>
      {last ? (
        <p className="mt-0.5 text-[12px] text-secondary">
          {t('contextRequest.entry.of', {
            shown: text.length.toLocaleString(locale),
            total: last.total_chars.toLocaleString(locale),
          })}
          {last.truncated ? ` · ${t('contextRequest.entry.storedClipped')}` : ''}
        </p>
      ) : null}
      {gap ? <Note>{t('contextRequest.entry.gap')}</Note> : null}
      {last && next !== null ? (
        <ShowMore busy={loading} onClick={() => load(next)}>
          {t(loading ? 'contextRequest.entry.loading' : 'contextRequest.entry.more')}
        </ShowMore>
      ) : loading ? (
        <Note>{t('contextRequest.entry.loading')}</Note>
      ) : null}
    </div>
  );
}

export function Excluded({ rebuilt }: { rebuilt: ReconstructedCompositionApi }) {
  const { t, locale } = useLocale();
  const lines: string[] = [];
  for (const reason of EXCLUDED_REASONS) {
    const count = rebuilt.excluded[reason] ?? 0;
    if (count > 0) {
      lines.push(
        t(`contextRequest.excluded.${reason}` as TranslationKey, {
          count: count.toLocaleString(locale),
        }),
      );
    }
  }
  // The runs a fork copied are stored with the task it came from, which the line links to.
  const copied = t('contextRequest.copied', { count: rebuilt.copied_turns });
  if (rebuilt.copied_turns > 0) lines.push(copied);
  if (rebuilt.capped) lines.push(t('contextRequest.capped'));
  if (lines.length === 0) return null;
  return (
    <div className="mt-2 text-xs text-secondary">
      <p className="font-medium text-foreground">{t('contextRequest.excluded')}</p>
      <ul className="mt-0.5 space-y-0.5">
        {lines.map((line) => (
          <li key={line}>
            {line}
            {line === copied ? (
              <>
                {' '}
                <ForkParentLink />
              </>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
