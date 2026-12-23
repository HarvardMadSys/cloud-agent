'use client';

import { useRef } from 'react';
import { useLocale } from '@/components/providers';
import { Disclosing } from '@/components/ui/Disclosing';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { GlideOnChange } from '@/lib/glide';
import type { Translator } from '@/lib/i18n/translate';
import {
  getAgentFileOperations,
  type FileActivityRowApi,
  type FileOperationApi,
  type FileOperationsPageApi,
} from '@/lib/api/agents';
import { relativeTime } from '@/components/features/usage/usagePresent';
import type { OpenPoint, OpenTurn } from './ContextSections';
import {
  BASIS_LABEL,
  KIND_LABEL,
  KIND_MARK,
  STATUS_LABEL,
  STATUS_TONE,
  lineChurn,
  operationChurn,
  operationKey,
  rowHasUnsettled,
  splitPath,
} from './fileActivityPresent';
import { usePagedRead } from './usePagedRead';
import { CHANGE_INK } from '@/components/features/agents/changeInks';
import { CHIP } from '@/components/features/agents/chipInks';

const OPERATIONS_PAGE = 40;

/** A failed read of the files or of one file's operations, in the list's place or over its rows. */
export function FileReadError({ onRetry }: { onRetry: () => void }) {
  const { t } = useLocale();
  return (
    <p className="flex flex-wrap items-center gap-2 border-t border-border px-3 py-2 text-xs text-secondary">
      {t('files.loadError')}
      <button
        type="button"
        onClick={onRetry}
        className="ui-button ui-button-ghost min-h-7 px-2 text-[12px] [@media(pointer:coarse)]:min-h-11"
      >
        {t('common.retry')}
      </button>
    </p>
  );
}

export function FileRow({
  row,
  jobId,
  conversationKey,
  open,
  onToggle,
  nowMs,
  onOpenPoint,
  onOpenTurn,
  revision,
}: {
  row: FileActivityRowApi;
  jobId: string;
  conversationKey: string;
  open: boolean;
  onToggle: () => void;
  nowMs: number;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
  /** The section's own: an expanded file reads again with it. */
  revision: string;
}) {
  const { t } = useLocale();
  const parts = splitPath(row.path);
  return (
    <Disclosing
      as="li"
      open={open}
      // `shrink-0` is what makes the bounded list scroll: a flex column would squeeze its rows to
      // fit.
      className={`min-w-0 shrink-0 rounded-md [&:nth-child(even)]:bg-surface-muted/60 ${
        open ? 'bg-surface-hover' : ''
      }`}
      data-open={open ? 'true' : 'false'}
    >
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        title={row.path}
        aria-label={t(open ? 'files.collapse' : 'files.expand', { name: row.name })}
        className="ui-focus-ring flex w-full min-w-0 items-center gap-1.5 rounded-md px-1.5 py-1 text-left hover:bg-surface-hover [@media(max-width:380px)]:flex-wrap"
      >
        <DisclosureChevron open={open} className="text-muted" />
        <span
          aria-hidden="true"
          className={`inline-flex h-4 min-w-6 shrink-0 items-center justify-center rounded px-1 text-[12px] font-bold leading-none ${
            KIND_MARK[row.file_kind] ?? KIND_MARK.other
          }`}
        >
          {row.type_label}
        </span>
        {/* Only the directory shrinks, so a narrow row keeps the file name. */}
        <span className="flex min-w-0 flex-1 items-baseline">
          {parts.directory ? (
            <span className="min-w-0 shrink truncate text-muted">{parts.directory}</span>
          ) : null}
          <span className="min-w-0 max-w-full shrink-0 truncate font-medium text-foreground">
            {parts.name}
          </span>
        </span>
        <RowSummary row={row} nowMs={nowMs} />
      </button>
      {open ? (
        <Operations
          jobId={jobId}
          conversationKey={conversationKey}
          path={row.path}
          nowMs={nowMs}
          onOpenPoint={onOpenPoint}
          onOpenTurn={onOpenTurn}
          revision={revision}
        />
      ) : null}
    </Disclosing>
  );
}

function RowSummary({ row, nowMs }: { row: FileActivityRowApi; nowMs: number }) {
  const { t, locale } = useLocale();
  // A read-only file has no churn; a pair of zeros would read as a measured result.
  const churn = row.writes > 0 ? lineChurn(row) : null;
  let warning: string | null = null;
  if (rowHasUnsettled(row)) {
    warning =
      row.failed > 0
        ? t('files.row.failed', { count: row.failed })
        : t('files.row.unsettled', { count: row.pending + row.not_recorded });
  }
  return (
    <span className="flex shrink-0 items-center gap-1.5 tabular-nums">
      {warning ? (
        <span className="text-status-warning" title={warning}>
          <span aria-hidden="true">!</span>
          <span className="sr-only">{warning}</span>
        </span>
      ) : null}
      <Count value={row.reads} label={t('files.filter.read')} colour={CHIP.slate} />
      <Count value={row.writes} label={t('files.filter.written')} colour={CHIP.emerald} />
      <Count value={row.searches} label={t('files.filter.searched')} colour={CHIP.amber} />
      <Count value={row.images} label={t('files.filter.images')} colour={CHIP.pink} />
      {churn ? (
        <span
          className="whitespace-nowrap"
          title={churn.unknown ? t('files.churnUnknownTip') : t('files.churnTip')}
        >
          <span className={CHANGE_INK.added}>{churn.added}</span>{' '}
          <span className={CHANGE_INK.deleted}>{churn.removed}</span>
        </span>
      ) : null}
      <time
        dateTime={row.last_at ?? undefined}
        className="whitespace-nowrap text-[12px] text-muted"
      >
        {row.last_at ? relativeTime(row.last_at, nowMs, locale) : t('files.noTime')}
      </time>
    </span>
  );
}

function Count({ value, label, colour }: { value: number; label: string; colour: string }) {
  if (value <= 0) return null;
  return (
    <span
      className={`inline-flex h-4 min-w-4 items-center justify-center gap-0.5 rounded-full px-1 text-[12px] font-semibold leading-none ${colour}`}
      title={label}
    >
      <span aria-hidden="true" className="text-[7px]">
        ●
      </span>
      {value.toLocaleString('en-US')}
      <span className="sr-only">{label}</span>
    </span>
  );
}

function Operations({
  jobId,
  conversationKey,
  path,
  nowMs,
  onOpenPoint,
  onOpenTurn,
  revision,
}: {
  jobId: string;
  conversationKey: string;
  path: string;
  nowMs: number;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
  revision: string;
}) {
  const { t, locale } = useLocale();
  const { pages, error, retry, loadMore, loadingMore, moreError } =
    usePagedRead<FileOperationsPageApi>(
      `${conversationKey}\u0000${path}`,
      `${jobId}:${revision}`,
      (cursor, signal) =>
        getAgentFileOperations(jobId, path, { limit: OPERATIONS_PAGE, cursor }, signal),
    );

  const body = useRef<HTMLDivElement>(null);
  const failed = error ? <FileReadError onRetry={retry} /> : null;
  const operations = pages.flatMap((page) => page.operations);
  const last = pages.at(-1);
  return (
    <div ref={body} data-disclosure-body="">
      {/* The files under this one move on as its operations come in. */}
      <GlideOnChange on={pages.length} target={body} within={() => body.current!.closest('ul')} />
      {last ? (
        <div className="mb-1 ml-4 mr-1 border-l-2 border-border py-1 pl-2">
          {failed}
          {operations.length === 0 ? (
            <p className="text-[12px] text-secondary">{t('files.ops.none')}</p>
          ) : (
            <ol aria-label={t('files.ops.label', { name: path })} className="grid gap-px">
              {operations.map((operation) => (
                <OperationRow
                  key={operationKey(operation)}
                  operation={operation}
                  nowMs={nowMs}
                  onOpenPoint={onOpenPoint}
                  onOpenTurn={onOpenTurn}
                />
              ))}
            </ol>
          )}
          <p className="flex flex-wrap items-center gap-2 text-[12px] text-secondary">
            <span>
              {t('files.ops.recorded', {
                shown: operations.length.toLocaleString(locale),
                total: pages[0].total.toLocaleString(locale),
              })}
            </span>
            {moreError ? <span>{t('files.moreError')}</span> : null}
            {last.next_cursor ? (
              <button
                type="button"
                onClick={() => void loadMore()}
                disabled={loadingMore}
                className="ui-button ui-button-ghost min-h-6 px-1.5 text-[12px] [@media(pointer:coarse)]:min-h-11"
              >
                {t(
                  loadingMore
                    ? 'files.loadingMore'
                    : moreError
                      ? 'common.retry'
                      : 'files.ops.earlier',
                )}
              </button>
            ) : null}
          </p>
        </div>
      ) : (
        (failed ?? (
          <p className="border-t border-border px-3 py-2 text-muted">{t('common.loading')}</p>
        ))
      )}
    </div>
  );
}

/** What a compact operation row cannot show inline, for its tooltip. */
function operationDetail(operation: FileOperationApi, t: Translator): string {
  const parts: string[] = [];
  if (operation.attempt_no > 1) {
    parts.push(t('files.ops.attempt', { n: operation.attempt_no }));
  }
  if (operation.patch_index !== null && operation.patch_files !== null) {
    parts.push(
      t('files.ops.patchPart', {
        index: operation.patch_index,
        total: operation.patch_files,
      }),
    );
  }
  if (operation.renamed_to) {
    parts.push(t('files.ops.renamedTo', { path: operation.renamed_to }));
  }
  if (operation.clipped) parts.push(t('files.ops.clipped'));
  if (operation.subagent) parts.push(t('files.ops.subagent'));
  if (operation.superseded) parts.push(t('files.ops.superseded'));
  if (operation.path === null) {
    parts.push(`${t('files.ops.unknownScope')} (${t(BASIS_LABEL[operation.path_basis])})`);
  }
  return parts.join(' · ');
}

function OperationRow({
  operation,
  nowMs,
  onOpenPoint,
  onOpenTurn,
}: {
  operation: FileOperationApi;
  nowMs: number;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t, locale } = useLocale();
  const churn = operationChurn(operation);
  const at = operation.at ? relativeTime(operation.at, nowMs, locale) : t('files.noTime');
  const step = operation.result_event_id ?? operation.event_id;
  return (
    <li
      className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 rounded px-1 py-0.5 text-[12px] hover:bg-surface-hover"
      data-status={operation.status}
    >
      <span className="w-11 shrink-0 text-secondary" title={operation.action}>
        {t(KIND_LABEL[operation.kind])}
      </span>
      <span
        className="max-w-[9rem] shrink-0 truncate rounded-full border border-border px-1.5 text-[12px] text-secondary"
        title={operation.tool || operation.action}
      >
        {operation.tool || operation.action}
      </span>
      <span
        className="min-w-0 flex-1 truncate text-secondary"
        title={operationDetail(operation, t) || undefined}
      >
        {t('files.ops.turn', { turn: operation.turn_no })}
        {operation.attempt_no > 1
          ? ` · ${t('files.ops.attempt', { n: operation.attempt_no })}`
          : ''}
        {' · '}
        {at}
        {operation.superseded ? ' ↻' : ''}
        {operation.status !== 'succeeded' ? (
          <span className={STATUS_TONE[operation.status]}>
            {' · '}
            {t(STATUS_LABEL[operation.status])}
          </span>
        ) : null}
      </span>
      {churn ? (
        <span className="shrink-0 whitespace-nowrap tabular-nums">
          <span className={CHANGE_INK.added}>{churn.added}</span>{' '}
          <span className={CHANGE_INK.deleted}>{churn.removed}</span>
        </span>
      ) : null}
      <span className="ml-auto flex shrink-0 gap-0.5">
        <button
          type="button"
          onClick={() =>
            onOpenPoint({ jobId: operation.job_id, turnNo: operation.turn_no, eventId: step })
          }
          className="ui-focus-ring rounded px-1 text-[12px] text-secondary hover:bg-surface-raised hover:text-foreground [@media(pointer:coarse)]:min-h-11"
        >
          {t('files.ops.step')}
        </button>
        <button
          type="button"
          onClick={() => onOpenTurn(operation.job_id, operation.turn_no)}
          className="ui-focus-ring rounded px-1 text-[12px] text-secondary hover:bg-surface-raised hover:text-foreground [@media(pointer:coarse)]:min-h-11"
        >
          {t('files.ops.turnLink')}
        </button>
      </span>
    </li>
  );
}
