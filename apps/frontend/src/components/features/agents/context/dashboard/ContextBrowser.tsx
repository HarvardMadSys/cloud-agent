'use client';

// What the selected request carried, part by part. Adapted from bowenliang123/dsh-context
// `src/client/components/browser.tsx` (Apache-2.0, commit
// 32982aa6aa2c70fbda6b81281de98a72ea625001). The items are the platform's reconstruction from
// stored events: estimates. The total and the rows are the request's ledger, which the bar at the
// top of the view draws too, and a change is counted by item identity.

import { useState, type ComponentProps, type ReactNode } from 'react';
import { useLocale } from '@/components/providers';
import { BackIcon, ForwardIcon } from '@/components/ui/icons';
import { Disclosure } from '@/components/ui/Disclosure';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import type { ContextPointApi, RequestCompositionApi } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatTokens } from '@/lib/metricFormat';
import type { CardNote } from '../CardInfo';
import type { OpenPoint, OpenTurn } from '../ContextSections';
import { useLateContent } from '../lateContent';
import { BoundaryNote, Excluded, NativeSection, Note, ProviderInput } from '../RequestComposition';
import { DashCard, TOOLBAR } from './DashCard';
import { ItemsStrip } from './ItemsStrip';
import { LargestItems } from './LargestItems';
import { PartsTable, type OpenPart } from './PartsTable';
import { OtherPrefixes, type PermissionsLink } from './PrefixRows';
import { requestLedger } from './requestLedger';
import { useComposition, type CompositionCache, type LoadedComposition } from './useComposition';

type Base = 'step' | 'turn';

/** The request a delta compares with: the previous one, or the previous turn's last. */
export function basePoint(
  points: ContextPointApi[],
  point: ContextPointApi,
  base: Base,
): ContextPointApi | null {
  const at = points.findIndex((p) => p.index === point.index);
  if (base === 'step') return points[at - 1] ?? null;
  return points.slice(0, Math.max(0, at)).findLast((p) => p.turn_no < point.turn_no) ?? null;
}

export function ContextBrowser({
  jobId,
  compositions,
  current,
  points,
  selected,
  onSelect,
  part,
  onPart,
  permissions,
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
  part: OpenPart;
  onPart: (key: string | null) => void;
  /** Opens the task's tool permissions; absent with none to set. */
  permissions?: PermissionsLink;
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
  if (!point || !shown) {
    return (
      <DashCard title={t('dashboard.browser.title')}>
        <Note>{t('context.empty')}</Note>
      </DashCard>
    );
  }
  const at = points.indexOf(point);
  const composition = current.value;
  const ledger = composition ? requestLedger(composition) : null;
  const title = t('dashboard.browser.request', {
    index: (shown.index + 1).toLocaleString(locale),
    turn: shown.turn_no,
  });
  return (
    <DashCard
      title={t('dashboard.browser.title')}
      notes={browserNotes(composition, t)}
      aside={<CompareControl base={base} onBase={setBase} />}
    >
      <div className={`${TOOLBAR} mb-3`}>
        <Pager points={points} at={at} onSelect={onSelect}>
          {title}
        </Pager>
        {ledger ? (
          <p className="text-[12px] text-secondary">
            {t('dashboard.window.parts')}{' '}
            <span className="font-medium tabular-nums text-foreground">
              {formatTokens(ledger.estimate)}
            </span>
          </p>
        ) : null}
      </div>
      {readState(current, point).map((key) => (
        <Note key={key}>{t(key)}</Note>
      ))}
      <div ref={late}>
        {composition && ledger ? (
          <Carried
            composition={composition}
            base={before.loading ? null : before.value}
            ledger={ledger}
            jobId={jobId}
            part={part}
            onPart={onPart}
            permissions={permissions}
            onOpenPoint={onOpenPoint}
            onOpenTurn={onOpenTurn}
          />
        ) : null}
      </div>
    </DashCard>
  );
}

/** All that the request carried: in order, by part, its largest items, and where it was read. */
function Carried({ composition, ...table }: ComponentProps<typeof PartsTable>) {
  const { t } = useLocale();
  const { ledger, jobId, onOpenPoint, onOpenTurn } = table;
  const rebuilt = composition.reconstructed;
  return (
    <>
      <ItemsStrip entries={rebuilt.entries} />
      <PartsTable composition={composition} {...table} />
      <OtherPrefixes prefix={composition.prefix} />
      <LargestItems
        entries={rebuilt.entries}
        total={ledger.estimate}
        jobId={jobId}
        onOpenPoint={onOpenPoint}
        onOpenTurn={onOpenTurn}
      />
      <BoundaryNote rebuilt={rebuilt} />
      <Disclosure
        className="mt-3 text-[13px]"
        summary={t('dashboard.browser.sources')}
        summaryClassName="text-secondary"
      >
        <ProviderInput request={composition.request} />
        <Note>{t('contextRequest.reconstructed.note')}</Note>
        {rebuilt.entries_omitted > 0 ? (
          <Note>{t('contextRequest.native.omitted', { count: rebuilt.entries_omitted })}</Note>
        ) : null}
        <Excluded rebuilt={rebuilt} />
        <NativeSection composition={composition} />
      </Disclosure>
    </>
  );
}

/** What stands in for the parts, or beside those of the request before. */
function readState(current: LoadedComposition, point: ContextPointApi): TranslationKey[] {
  const states: TranslationKey[] = [];
  if (current.loading && !current.value) states.push('contextRequest.loading');
  if (current.error) states.push('contextRequest.error');
  if (point.event_id === null) states.push('contextRequest.noEvent');
  return states;
}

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
  if (reconstructed.boundary) {
    notes.push({ text: t('contextRequest.reconstructed.preserve') });
  }
  return notes;
}

/** Which request the Change column compares with. */
function CompareControl({ base, onBase }: { base: Base; onBase: (base: Base) => void }) {
  const { t } = useLocale();
  return (
    <div className="flex items-center gap-2">
      <span aria-hidden="true" className="text-[12px] text-secondary">
        {t('dashboard.browser.versus')}
      </span>
      <SegmentedControl
        kind="pressed"
        size="sm"
        className="-my-1"
        label={t('dashboard.browser.base')}
        value={base}
        onChange={onBase}
        items={[
          { value: 'step', label: t('dashboard.trend.step') },
          { value: 'turn', label: t('dashboard.trend.turn') },
        ]}
      />
    </div>
  );
}

/** The request shown, between the ways to the one before it and the one after. */
function Pager({
  points,
  at,
  onSelect,
  children,
}: {
  points: ContextPointApi[];
  at: number;
  onSelect: (index: number) => void;
  children: ReactNode;
}) {
  const { t } = useLocale();
  const button =
    'ui-icon-button ui-button-ghost [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11';
  return (
    <div className="-ml-2 flex items-center">
      <button
        type="button"
        aria-label={t('dashboard.browser.previous')}
        disabled={at <= 0}
        onClick={() => onSelect(points[at - 1].index)}
        className={button}
      >
        <BackIcon size={14} />
      </button>
      <button
        type="button"
        aria-label={t('dashboard.browser.next')}
        disabled={at >= points.length - 1}
        onClick={() => onSelect(points[at + 1].index)}
        className={button}
      >
        <ForwardIcon size={14} />
      </button>
      <p className="ml-1.5 text-[13px] font-medium tabular-nums text-foreground">{children}</p>
    </div>
  );
}
