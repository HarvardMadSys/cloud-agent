'use client';

// One command execution, expandable to its recorded cwd, exit code and output. Recorded text is
// only ever a React text node, never set as HTML.

import { useState } from 'react';
import { useLocale } from '@/components/providers';
import { readAttemptRecords, type CommandExecutionApi } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';
import { apply } from '@/lib/trajectory/apply';
import type { ToldSpan } from '@/lib/api/agents/spans';
import { useAction } from '@/lib/useAction';
import { readableValue } from '@/components/features/agents/adapt/events';
import { CHIP } from '@/components/features/agents/chipInks';
import { Disclosing } from '@/components/ui/Disclosing';
import { ErrorText } from '@/components/ui/ErrorText';
import { ShowMore } from '@/components/ui/ShowMore';
import type { OpenPoint, OpenTurn } from '../ContextSections';
import { clip, statusTone } from './commandsPresent';
import { CodeBox } from '@/components/ui/CodeBox';

const STATUS_LABEL: Record<CommandExecutionApi['status'], TranslationKey> = {
  running: 'executions.status.running',
  completed: 'executions.status.completed',
  failed: 'executions.status.failed',
  stopped: 'executions.status.stopped',
  left_running: 'executions.status.leftRunning',
  unknown: 'executions.status.unknown',
};

export function CommandRow({
  execution,
  onOpenPoint,
  onOpenTurn,
}: {
  execution: CommandExecutionApi;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t, locale } = useLocale();
  const [open, setOpen] = useState(false);
  const tone = statusTone(execution.status);
  const duration = formatDuration(execution.duration_ms);
  const durationTip = execution.duration_measured ? undefined : t('executions.duration.eventsTip');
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
          {isToolError(execution) ? ' !' : ''}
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
            key={`${execution.status}:${execution.output_chars}`}
            execution={execution}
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
  onOpenPoint,
  onOpenTurn,
}: {
  execution: CommandExecutionApi;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t, locale } = useLocale();
  const [whole, setWhole] = useState<ToldSpan | null>(null);
  const { busy: loading, error, run } = useAction(() => t('executions.details.loadFailed'));
  const facts = rowFacts(execution, t);
  const output = whole ? readableValue(whole.output) : execution.output_preview;
  const cut = whole ? whole.facts.output_truncated : execution.output_truncated;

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
            <CodeBox label={t('executions.details.command')} height="sm">
              {execution.command}
            </CodeBox>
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
              <CodeBox label={t('executions.details.result')} height="sm" className="mt-0.5">
                {output}
              </CodeBox>
            ) : (
              <p className="text-secondary">{t('executions.details.noOutput')}</p>
            )}
            {cut ? (
              <p className="mt-1 text-[12px] text-secondary">{t('executions.details.truncated')}</p>
            ) : null}
            {execution.output_truncated && !whole ? (
              <ShowMore
                busy={loading}
                onClick={() => void run(async () => setWhole(await wholeCommand(execution)))}
              >
                {t(loading ? 'executions.details.loading' : 'executions.details.loadFull')}
              </ShowMore>
            ) : null}
            {error ? (
              <ErrorText role="alert" className="mt-1 text-[12px]">
                {error}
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
              spanId: execution.span_id,
            })
          }
          className="ui-button ui-button-secondary px-2 text-[12px]"
        >
          {t('executions.openStep')}
        </button>
        <button
          type="button"
          onClick={() => onOpenTurn(execution.job_id, execution.turn_no)}
          className="ui-button ui-button-ghost px-2 text-[12px]"
        >
          {t('executions.openTurn')}
        </button>
      </div>
    </div>
  );
}

/** The command with all of its output, from the log of its attempt. */
async function wholeCommand({ job_id, span_id }: CommandExecutionApi): Promise<ToldSpan> {
  const [attemptId, no] = span_id.split(':').map(Number);
  let span: ToldSpan | undefined;
  const { records } = await readAttemptRecords(job_id, attemptId, { spans: [no] });
  for (const record of records) {
    span = apply(span, record);
  }
  if (!span) throw new Error('The log of the command is gone.');
  return span;
}

/** The tool failed, and not by the exit code of what it ran. */
function isToolError({ status, exit_code }: CommandExecutionApi): boolean {
  return status === 'failed' && !exit_code;
}

function rowFacts(execution: CommandExecutionApi, t: Translator): string[] {
  const facts: string[] = [];
  if (isToolError(execution)) facts.push(t('executions.toolError'));
  if (execution.superseded) facts.push(t('executions.superseded'));
  if (execution.command_truncated) facts.push(t('executions.details.commandTruncated'));
  return facts;
}
