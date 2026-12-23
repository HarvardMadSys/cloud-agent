'use client';

// One command execution, expandable to its recorded cwd, exit code and output. Recorded text is
// only ever a React text node, never set as HTML.

import { useState } from 'react';
import { useLocale } from '@/components/providers';
import { getEventContent, type CommandExecutionApi } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';
import { CHIP } from '@/components/features/agents/chipInks';
import { Disclosing } from '@/components/ui/Disclosing';
import { ErrorText } from '@/components/ui/ErrorText';
import type { OpenPoint, OpenTurn } from '../ContextSections';
import { OUTPUT_CLIP, clip, statusTone } from './commandsPresent';

const STATUS_LABEL: Record<CommandExecutionApi['status'], TranslationKey> = {
  running: 'executions.status.running',
  completed: 'executions.status.completed',
  failed: 'executions.status.failed',
  unknown: 'executions.status.unknown',
};

export function CommandRow({
  execution,
  jobId,
  onOpenPoint,
  onOpenTurn,
}: {
  execution: CommandExecutionApi;
  jobId: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t, locale } = useLocale();
  const [open, setOpen] = useState(false);
  const tone = statusTone(execution.status);
  const duration = formatDuration(execution.duration_ms);
  const durationTip =
    execution.duration_basis === 'events' ? t('executions.duration.eventsTip') : undefined;
  // What the dense row cannot show inline.
  const tooltip = [t(STATUS_LABEL[execution.status]), ...rowFacts(execution, t)];
  if (execution.exit_code == null) tooltip.push(t('executions.noExit'));
  return (
    <Disclosing as="li" open={open} className="min-w-0">
      <button
        type="button"
        aria-expanded={open}
        aria-label={t(open ? 'executions.collapse' : 'executions.expand', {
          command: clip(execution.command, 60),
        })}
        onClick={() => setOpen((value) => !value)}
        className="ui-focus-ring flex w-full min-w-0 items-center gap-1.5 rounded-md px-1.5 py-1 text-left text-[12px] leading-tight hover:bg-surface-hover"
      >
        <span aria-hidden="true" className={`w-3 shrink-0 text-center font-mono ${tone.className}`}>
          {tone.glyph}
        </span>
        <span className="min-w-0 flex-1 truncate font-mono text-foreground">
          {clip(execution.command, 160)}
        </span>
        {execution.background ? (
          <span className={`shrink-0 rounded px-1 text-[12px] ${CHIP.teal}`}>
            {t('executions.background')}
          </span>
        ) : null}
        <span className="shrink-0 text-[12px] text-secondary" title={tooltip.join(' · ')}>
          {t(STATUS_LABEL[execution.status])}
          {execution.exit_code != null ? ` ${execution.exit_code}` : ''}
          {execution.tool_error ? ' !' : ''}
          {execution.superseded ? ' ↻' : ''}
        </span>
        {duration ? (
          <span
            className="w-14 shrink-0 whitespace-nowrap text-right tabular-nums text-muted"
            title={durationTip}
            aria-label={durationTip}
          >
            {duration}
          </span>
        ) : (
          <span className="w-14 shrink-0 text-right text-[12px] text-muted">—</span>
        )}
        <span
          className="hidden w-14 shrink-0 truncate text-right font-mono text-[12px] text-muted sm:block"
          title={t('executions.turnAttemptTip', {
            turn: execution.turn_no,
            attempt: execution.attempt_no,
          })}
        >
          {t('executions.turnAttempt', {
            turn: execution.turn_no,
            attempt: execution.attempt_no,
          })}
        </span>
        {execution.at ? (
          <time
            className="hidden w-16 shrink-0 text-right tabular-nums text-[12px] text-muted md:block"
            dateTime={execution.at}
          >
            {new Date(execution.at).toLocaleTimeString(locale, {
              hour: '2-digit',
              minute: '2-digit',
            })}
          </time>
        ) : null}
        <span
          className="w-14 shrink-0 truncate text-right font-mono text-[12px] text-secondary"
          title={execution.program ?? undefined}
        >
          {execution.program}
        </span>
      </button>
      {open ? (
        <div data-disclosure-body="">
          <CommandDetails
            key={`${jobId}:${execution.id}:${execution.result_event_id}`}
            execution={execution}
            jobId={jobId}
            onOpenPoint={onOpenPoint}
            onOpenTurn={onOpenTurn}
          />
        </div>
      ) : null}
    </Disclosing>
  );
}

function CommandDetails({
  execution,
  jobId,
  onOpenPoint,
  onOpenTurn,
}: {
  execution: CommandExecutionApi;
  jobId: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t, locale } = useLocale();
  const [full, setFull] = useState<string | null>(null);
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const facts = rowFacts(execution, t);
  const output = full ?? clip(execution.output_preview, OUTPUT_CLIP);
  // More of the stored result exists: as the last page read says, or the preview flag before one.
  const canLoad =
    execution.result_event_id != null &&
    (nextOffset !== null || (full === null && execution.output_truncated));

  const load = async (offset: number) => {
    if (execution.result_event_id == null) return;
    setLoading(true);
    setFailed(false);
    try {
      const content = await getEventContent(jobId, execution.result_event_id, offset);
      if (!content) return setFailed(true);
      setFull((previous) => (offset === 0 ? content.text : (previous ?? '') + content.text));
      setNextOffset(content.next_offset);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      role="group"
      aria-label={t('executions.details.fields')}
      className="mb-1 mr-1 ml-4 rounded-md border border-border bg-surface-muted/60 p-1.5 text-[12px]"
    >
      <dl className="grid gap-1">
        {facts.length > 0 ? (
          <div className="flex flex-wrap gap-x-2 gap-y-0.5 text-[12px] text-secondary">
            {facts.map((fact) => (
              <span key={fact}>{fact}</span>
            ))}
          </div>
        ) : null}
        <div className="min-w-0">
          <dt className="text-[12px] text-secondary">{t('executions.details.command')}</dt>
          <dd className="mt-0.5">
            <pre className="mt-0.5 max-h-28 overflow-auto whitespace-pre-wrap break-words font-mono text-[12px] leading-snug text-foreground">
              {execution.command}
            </pre>
          </dd>
        </div>
        {execution.cwd ? (
          <div className="min-w-0">
            <dt className="text-[12px] text-secondary">{t('executions.details.cwd')}</dt>
            <dd className="mt-0.5 break-all font-mono text-[12px] text-foreground">
              {execution.cwd}
            </dd>
          </div>
        ) : null}
        <div className="min-w-0">
          <dt className="text-[12px] text-secondary">{t('executions.details.result')}</dt>
          <dd className="mt-0.5">
            <span className="mr-2 text-[12px] text-muted">
              {execution.exit_code != null
                ? t('executions.exit', { code: execution.exit_code })
                : t('executions.noExit')}
              {' · '}
              {t('executions.details.characters', {
                count: execution.output_chars.toLocaleString(locale),
              })}
            </span>
            {output ? (
              <pre className="mt-0.5 max-h-32 overflow-auto whitespace-pre-wrap break-words font-mono text-[12px] leading-snug text-foreground">
                {output}
              </pre>
            ) : (
              <p className="text-secondary">{t('executions.details.noOutput')}</p>
            )}
            {execution.output_truncated && nextOffset === null ? (
              <p className="mt-1 text-[12px] text-secondary">{t('executions.details.truncated')}</p>
            ) : null}
            {canLoad ? (
              <button
                type="button"
                onClick={() => void load(nextOffset ?? 0)}
                disabled={loading}
                className="ui-button ui-button-ghost mt-1 min-h-8 px-2 text-[12px]"
              >
                {loading
                  ? t('executions.details.loading')
                  : nextOffset !== null
                    ? t('executions.details.loadMore')
                    : t('executions.details.loadFull')}
              </button>
            ) : null}
            {failed ? (
              <ErrorText role="alert" className="mt-1 text-[12px]">
                {t('executions.details.loadFailed')}
              </ErrorText>
            ) : null}
          </dd>
        </div>
      </dl>
      <div className="mt-2 flex flex-wrap gap-1">
        <button
          type="button"
          onClick={() =>
            onOpenPoint({
              jobId: execution.job_id,
              turnNo: execution.turn_no,
              eventId: execution.event_id,
            })
          }
          className="ui-button ui-button-secondary min-h-8 px-2 text-[12px]"
        >
          {t('executions.openStep')}
        </button>
        <button
          type="button"
          onClick={() => onOpenTurn(execution.job_id, execution.turn_no)}
          className="ui-button ui-button-ghost min-h-8 px-2 text-[12px]"
        >
          {t('executions.openTurn')}
        </button>
      </div>
    </div>
  );
}

function rowFacts(execution: CommandExecutionApi, t: Translator): string[] {
  const facts: string[] = [];
  if (execution.tool_error) facts.push(t('executions.toolError'));
  if (execution.superseded) facts.push(t('executions.superseded'));
  if (execution.command_truncated) facts.push(t('executions.details.commandTruncated'));
  return facts;
}
