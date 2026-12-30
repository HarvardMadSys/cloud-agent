'use client';

import { useEffect, useState } from 'react';

import { utcDayName } from '@/components/features/admin/dates';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import { About } from '@/components/ui/About';
import { Button } from '@/components/ui/Button';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { EmptyState } from '@/components/ui/EmptyState';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { TableScroll } from '@/components/ui/TableScroll';
import type {
  OperatorModelConnection,
  OperatorModelUsage,
  OperatorModelUsageRow,
} from '@/lib/api/adminOperatorModels';
import { compactCount } from '@/lib/metricFormat';
import { formatUsd, formatUsdCost } from '@/lib/money';
import { useAction } from '@/lib/useAction';

import { AccountName } from '../accountNames';
import { connectionUsage } from '../reads/models';
import { number } from '../shared';
import { isAccessDenied, providedFailure, leavesOut, usageTotals, utcDay } from './connectionForm';
import { CostChart } from './CostChart';

const inputClass = 'ui-input w-full';
// A figure can have a note under it, so a row's cells line up at their first lines.
const cell = `${DATA_TD} !align-top`;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

function CountCell({ value, note }: { value: number; note?: string }) {
  return (
    <td className={`${cell} ${NUMERIC}`}>
      {number(value)}
      {note ? ' ' : null}
      {note ? (
        <span className="block whitespace-nowrap text-[12px] leading-4 text-secondary">{note}</span>
      ) : null}
    </td>
  );
}

function UsageRow({ row }: { row: OperatorModelUsageRow }) {
  const { locale, t } = useLocale();
  const estimated = row.estimated_requests > 0;
  const written = row.cache_write_tokens > 0;
  return (
    <tr className={DATA_ROW}>
      <td className={`${cell} whitespace-nowrap tabular-nums`}>
        {utcDayName(row.day, { locale, year: 'always' })}
      </td>
      <td className={`${cell} max-w-64`}>
        <AccountName id={row.account_id} recorded={row.email || null} localized />
      </td>
      <td className={`${cell} min-w-44 break-all font-mono text-[13px]`}>{row.model}</td>
      <CountCell
        value={row.requests}
        note={
          estimated
            ? t('adminModels.usage.estimated', { count: number(row.estimated_requests) })
            : undefined
        }
      />
      <CountCell value={row.input_tokens} />
      <CountCell
        value={row.cache_read_tokens}
        note={
          written
            ? t('adminModels.usage.cacheWritten', { count: number(row.cache_write_tokens) })
            : undefined
        }
      />
      <CountCell value={row.output_tokens} />
      <td className={`${cell} whitespace-nowrap ${NUMERIC}`}>{formatUsdCost(row.cost_microusd)}</td>
    </tr>
  );
}

function UsageTable({ usage }: { usage: OperatorModelUsage }) {
  const t = useT();
  const count = `${DATA_TH} ${NUMERIC}`;
  return (
    <TableScroll localized label={t('adminModels.usage.table')}>
      <table className={`${DATA_TABLE} min-w-[52rem]`}>
        <caption className="sr-only">{t('adminModels.usage.table')}</caption>
        <thead>
          <tr>
            <th scope="col" className={DATA_TH}>
              {t('adminModels.usage.day')}
            </th>
            <th scope="col" className={DATA_TH}>
              {t('adminModels.accounts.account')}
            </th>
            <th scope="col" className={DATA_TH}>
              {t('adminModels.accounts.model')}
            </th>
            <th scope="col" className={count}>
              {t('adminModels.usage.requests')}
            </th>
            <th scope="col" className={count}>
              {t('adminModels.usage.inputTokens')}
            </th>
            <th scope="col" className={count}>
              {t('adminModels.usage.cachedTokens')}
            </th>
            <th scope="col" className={count}>
              {t('adminModels.usage.outputTokens')}
            </th>
            <th scope="col" className={count}>
              {t('adminModels.usage.cost')}
            </th>
          </tr>
        </thead>
        <tbody>
          {usage.rows.map((row) => (
            <UsageRow key={`${row.day}:${row.account_id}:${row.model}`} row={row} />
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}

interface Range {
  from: string;
  to: string;
}

function RangeForm({
  range,
  busy,
  onChange,
  onShow,
}: {
  range: Range;
  busy: boolean;
  onChange: (range: Range) => void;
  onShow: () => void;
}) {
  const t = useT();
  const { from, to } = range;
  const valid = DAY.test(from) && DAY.test(to) && from <= to;
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (valid) onShow();
      }}
      className="grid gap-2 sm:grid-cols-[1fr_1fr_auto] sm:items-end"
    >
      <FormField label={t('adminModels.usage.from')}>
        <input
          type="date"
          className={inputClass}
          value={from}
          max={to}
          onChange={(event) => onChange({ from: event.target.value, to })}
        />
      </FormField>
      <FormField label={t('adminModels.usage.to')}>
        <input
          type="date"
          className={inputClass}
          value={to}
          min={from}
          onChange={(event) => onChange({ from, to: event.target.value })}
        />
      </FormField>
      <Button type="submit" className="min-w-28" disabled={!valid} busy={busy}>
        {t(busy ? 'adminModels.usage.loading' : 'adminModels.usage.show')}
      </Button>
      {valid ? null : (
        <p className="text-xs leading-5 text-status-error sm:col-span-3">
          {t('adminModels.usage.invalid')}
        </p>
      )}
    </form>
  );
}

function UsageFigures({
  usage,
  range,
  prices,
}: {
  usage: OperatorModelUsage;
  range: Range;
  prices: OperatorModelConnection['prices'];
}) {
  const t = useT();
  if (usage.rows.length === 0) {
    return <EmptyState className="text-sm">{t('adminModels.usage.empty')}</EmptyState>;
  }
  // A sum of only some of the rows would be too small.
  if (usage.truncated) {
    return (
      <>
        <p className="text-sm leading-6 text-status-warning">{t('adminModels.usage.truncated')}</p>
        <UsageTable usage={usage} />
      </>
    );
  }
  const total = usageTotals(usage);
  return (
    <>
      <StatStrip label={t('adminModels.usage.title')}>
        <Stat label={t('adminModels.usage.requests')} value={number(total.requests)} />
        <Stat label={t('adminModels.usage.tokens')} value={compactCount(total.tokens)} />
        <Stat label={t('adminModels.usage.estimatedCost')} value={formatUsd(total.cost)} />
      </StatStrip>
      {leavesOut(usage, prices) ? (
        <p className="text-[13px] leading-5 text-secondary">{t('adminModels.usage.leavesOut')}</p>
      ) : null}
      <CostChart usage={usage} from={range.from} to={range.to} />
      <UsageTable usage={usage} />
    </>
  );
}

/**
 * What accounts used of a connection. It opens with the last seven days as the page has
 * read them, and reads them again.
 * The cost is an estimate at the provider's listed prices, not what it charged, and nothing is
 * limited by it. A request whose answer named no usage is recorded by estimate, and said to be.
 */
export function UsageDialog({
  connection,
  onClose,
  onAccessDenied,
}: {
  connection: OperatorModelConnection;
  onClose: () => void;
  onAccessDenied: () => void;
}) {
  const t = useT();
  const account = useSignedInAccount();
  const { id, name } = connection;
  const [range, setRange] = useState<Range>(() => ({ from: utcDay(6), to: utcDay() }));
  const [shown, setShown] = useState(() => {
    const usage = connectionUsage.last(account, id, range.from, range.to);
    return usage && { usage, range };
  });
  const { busy, error, run } = useAction((cause) => providedFailure(cause, t));

  const show = (how: 'read' | 'reread') =>
    run(async () => {
      try {
        const usage = await connectionUsage[how](account, id, range.from, range.to);
        setShown({ usage, range });
      } catch (cause) {
        if (isAccessDenied(cause)) onAccessDenied();
        throw cause;
      }
    });
  useEffect(() => {
    // With nothing to show, the page may be reading it now, for the line under the name.
    void show(shown ? 'reread' : 'read');
    // Once, for the range the dialog opens with.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <DialogFrame
      size="3xl"
      title={t('adminModels.usage.of', { name })}
      headerEnd={
        <About name={t('adminModels.usage.title')}>
          <p>{t('adminModels.usage.description')}</p>
        </About>
      }
      closeLabel={t('adminModels.close')}
      onClose={onClose}
    >
      <div className="space-y-6">
        <RangeForm
          range={range}
          busy={Boolean(busy)}
          onChange={setRange}
          onShow={() => void show('reread')}
        />
        {error ? (
          <ErrorText role="alert" className="text-sm">
            {error}
          </ErrorText>
        ) : null}
        {!shown && busy ? (
          <LoadingLine className="text-sm">{t('common.loading')}</LoadingLine>
        ) : null}
        {shown ? (
          <UsageFigures usage={shown.usage} range={shown.range} prices={connection.prices} />
        ) : null}
      </div>
    </DialogFrame>
  );
}
