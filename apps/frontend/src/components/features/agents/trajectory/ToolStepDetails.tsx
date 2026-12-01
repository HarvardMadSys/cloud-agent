'use client';

// The tool detail: what one call actually asked for and what came back.
//
// Payload and Result are read from the stored events, never from the row
// preview. A field that was not recorded says so; a field that was recorded as
// false or 0 is shown as false or 0.

import { useMemo } from 'react';

import { useT } from '@/components/providers';
import type { Translator } from '@/lib/i18n/translate';
import {
  DetailRow,
  DetailRows,
  DetailSection,
  EmptyNote,
  STATUS_LABEL,
  TabPanel,
  TextBlock,
  TruncationNote,
  ValueBlock,
  recordedAt,
} from './StepDetailParts';
import { formatDuration } from '../conversation/TurnFooter';
import { isTruncatedPayload, type TrajectoryStep } from './trajectorySteps';
import { parseToolActivity, recordedDelegationReply } from '../conversation/toolActivity';
import { DelegationReplyDetails, ToolActivityDetails } from '../conversation/ToolActivityDetails';

import type { ToolTab } from './trajectoryInspectorTabs';

/** The sandbox's own measurement of one call, when the attempt recorded it. */
export interface ToolCallTelemetry {
  timingSource: 'exact' | 'message';
  durationMs: number | null;
}

// eslint-disable-next-line no-control-regex
const ANSI_PATTERN = /[\u001b\u009b][[()#;?]*(?:[0-9]{1,4}(?:;[0-9]{0,4})*)?[0-9A-ORZcf-nqry=><]/g;

/** Terminal colors are data, not instructions: drop the escapes, show the text. */
function stripAnsi(text: string): { text: string; stripped: boolean } {
  if (!ANSI_PATTERN.test(text)) return { text, stripped: false };
  return { text: text.replace(ANSI_PATTERN, ''), stripped: true };
}

function resultEmptyText(step: TrajectoryStep, t: Translator): string {
  if (!step.result) return '';
  if (step.result.text) return step.result.text;
  return step.result.eventIds.length ? t('stepDetails.noOutput') : '';
}

function ResultState({ step }: { step: TrajectoryStep }) {
  const t = useT();
  if (step.result) {
    const { text, stripped } = stripAnsi(resultEmptyText(step, t));
    return (
      <>
        <TextBlock text={text} what={t('stepDetails.result')} maxHeight="max-h-40" />
        {stripped ? (
          <p className="text-[11px] text-gray-400 dark:text-gray-500">
            {t('stepDetails.ansiStripped')}
          </p>
        ) : null}
      </>
    );
  }
  if (step.outputPreview) {
    return (
      <>
        <p className="text-[11px] text-gray-500 dark:text-gray-400">
          {t('stepDetails.partialOutput')}
        </p>
        <TextBlock
          text={stripAnsi(step.outputPreview).text}
          what={t('stepDetails.outputSoFar')}
          maxHeight="max-h-40"
        />
      </>
    );
  }
  if (step.status === 'waiting') {
    return <EmptyNote>{t('stepDetails.waitingResult')}</EmptyNote>;
  }
  return <EmptyNote>{t('stepDetails.noResult')}</EmptyNote>;
}

export function ToolStepDetails({
  step,
  tab,
  parent,
  delegatedSteps = [],
  telemetry,
  onSelectStep,
  onSelectTab,
}: {
  step: TrajectoryStep;
  tab: ToolTab;
  parent?: TrajectoryStep;
  delegatedSteps?: TrajectoryStep[];
  telemetry?: ToolCallTelemetry | null;
  onSelectStep?: (key: string) => void;
  onSelectTab: (tab: ToolTab) => void;
}) {
  const t = useT();
  const idPrefix = `step-${step.key}`;
  const callEvent = step.sourceEvents[0];
  const resultEvents = useMemo(
    () => step.sourceEvents.filter((event) => event.event_type === 'tool_result'),
    [step.sourceEvents],
  );
  // A step whose records disagree names no single call, so the attempt's own
  // measurement cannot be attributed to it either. Reading it anyway is what
  // put the first duplicate's duration back under a status the projection had
  // already declined to claim.
  const exactTiming =
    !step.ambiguity && telemetry?.timingSource === 'exact' && telemetry.durationMs !== null;

  const timingRows = (
    <DetailRows>
      <DetailRow
        label={t('stepDetails.started')}
        tone={exactTiming || !step.timing.startedAt ? 'muted' : 'default'}
      >
        {exactTiming ? t('stepDetails.notRecorded') : recordedAt(step.timing.startedAt, t)}
      </DetailRow>
      <DetailRow
        label={t('stepDetails.duration')}
        tone={step.timing.durationMs === null && !exactTiming ? 'muted' : 'default'}
      >
        {exactTiming
          ? formatDuration(telemetry.durationMs)
          : step.timing.durationMs === null
            ? t('stepDetails.notRecorded')
            : formatDuration(step.timing.durationMs)}
      </DetailRow>
      {!exactTiming && step.timing.finishedAt ? (
        <DetailRow label={t('stepDetails.finished')}>
          {recordedAt(step.timing.finishedAt, t)}
        </DetailRow>
      ) : null}
      <DetailRow
        label={t('stepDetails.timingSource')}
        tone={exactTiming || step.timing.source ? 'default' : 'muted'}
      >
        {t(
          exactTiming
            ? 'stepDetails.hooks'
            : step.timing.source === 'session_timestamps'
              ? 'stepDetails.sessionTimestamps'
              : 'stepDetails.notRecorded',
        )}
      </DetailRow>
    </DetailRows>
  );
  // Only the readings that need a caveat get a sentence. Exact hook timing has
  // no exposed boundaries, and a call whose records disagree claims no
  // measurement at all. An interval bracketed by two stored records is named by
  // the Timing source row, so it is not explained again here.
  const timingNote = exactTiming
    ? t('stepDetails.hookNote')
    : step.ambiguity
      ? t('stepDetails.ambiguousNote')
      : step.timing.source === 'session_timestamps'
        ? null
        : t('stepDetails.noWindowNote');

  if (tab === 'payload') {
    return (
      <TabPanel idPrefix={idPrefix} tab="payload">
        {step.payloadValue !== undefined ? (
          <ValueBlock value={step.payloadValue} what={t('stepDetails.arguments')} />
        ) : step.payloadPreview ? (
          <>
            <TextBlock text={step.payloadPreview} what={t('stepDetails.preview')} />
            <p className="text-[11px] text-gray-400 dark:text-gray-500">
              {t('stepDetails.previewOnly')}
            </p>
          </>
        ) : (
          <EmptyNote>{t('stepDetails.noPayload')}</EmptyNote>
        )}
        {step.truncated && callEvent ? <TruncationNote payload={callEvent.payload ?? {}} /> : null}
      </TabPanel>
    );
  }

  if (tab === 'result') {
    return (
      <TabPanel idPrefix={idPrefix} tab="result">
        {step.result ? (
          <>
            <TruncationNote payload={resultEvents[0]?.payload ?? {}} />
            <ResultState step={step} />
            {step.result.exitCode !== null ? (
              <DetailRows>
                <DetailRow
                  label={t('stepDetails.exitCode')}
                  tone={step.result.exitCode === 0 ? 'default' : 'error'}
                >
                  {step.result.exitCode}
                </DetailRow>
              </DetailRows>
            ) : null}
            {step.ambiguity === 'duplicate_result' ? (
              <p role="note" className="text-[11px] text-amber-700 dark:text-amber-300">
                {t('stepDetails.duplicateResult')}
              </p>
            ) : null}
          </>
        ) : (
          <>
            <ResultState step={step} />
            {resultEvents.length === 0 ? (
              <p className="text-[11px] text-gray-400 dark:text-gray-500">
                {t(
                  step.status === 'waiting'
                    ? 'stepDetails.attemptRunning'
                    : 'stepDetails.attemptEnded',
                )}
              </p>
            ) : null}
          </>
        )}
      </TabPanel>
    );
  }

  if (tab === 'schema') {
    return (
      <TabPanel idPrefix={idPrefix} tab="schema">
        <DetailRows>
          <DetailRow label={t('stepDetails.tool')}>
            <span className="font-mono">{step.toolName ?? step.label}</span>
          </DetailRow>
        </DetailRows>
        <EmptyNote>{t('stepDetails.noSchema')}</EmptyNote>
        <p className="text-[11px] text-gray-400 dark:text-gray-500">
          {t('stepDetails.schemaNote')}
        </p>
      </TabPanel>
    );
  }

  if (tab === 'timing') {
    return (
      <TabPanel idPrefix={idPrefix} tab="timing">
        {timingRows}
        {timingNote ? (
          <p className="text-[11px] text-gray-400 dark:text-gray-500">{timingNote}</p>
        ) : null}
      </TabPanel>
    );
  }

  const resultText = step.result ? stripAnsi(resultEmptyText(step, t)).text : '';
  const activity = parseToolActivity(
    step.toolName ?? step.label,
    step.payloadValue,
    step.mcpServer,
  );
  const resultPayload = resultEvents[0]?.payload ?? {};
  const reply = recordedDelegationReply({
    tool: step.toolName ?? step.label,
    input: step.payloadValue,
    mcpServer: step.mcpServer,
    resultState:
      step.ambiguity || step.status === 'unknown'
        ? 'unknown'
        : step.status === 'cancelled' || step.status === 'waiting' || step.status === 'failed'
          ? step.status
          : step.result
            ? 'received'
            : 'not_recorded',
    output: step.result?.text,
    isError: step.result?.isError,
    structuredOutput: resultPayload.structured_output,
    outputTruncated: isTruncatedPayload(resultPayload),
  });

  return (
    <TabPanel idPrefix={idPrefix} tab="summary">
      <DetailRows>
        <DetailRow label={t('stepDetails.hierarchy')}>
          {parent && onSelectStep ? (
            <button
              type="button"
              onClick={() => onSelectStep(parent.key)}
              className="text-left text-crimson hover:underline dark:text-crimson-light"
            >
              {t('stepDetails.assistantMessage')}
            </button>
          ) : (
            <span className="text-gray-400 dark:text-gray-500">{t('stepDetails.notRecorded')}</span>
          )}
        </DetailRow>
        <DetailRow
          label={t('stepDetails.status')}
          tone={
            step.status === 'failed' ? 'error' : step.status === 'waiting' ? 'muted' : 'default'
          }
        >
          {t(STATUS_LABEL[step.status])}
        </DetailRow>
      </DetailRows>
      {activity ? (
        <ToolActivityDetails
          activity={activity}
          output={step.result?.text}
          isError={step.result?.isError}
        />
      ) : null}
      {reply ? <DelegationReplyDetails reply={reply} /> : null}
      {delegatedSteps.length ? (
        <DetailSection title={t('subagent.activity')}>
          <ul className="space-y-1 border-l border-gray-200 pl-3 dark:border-white/10">
            {delegatedSteps.map((child) => (
              <li key={child.key}>
                <button
                  type="button"
                  onClick={() => onSelectStep?.(child.key)}
                  className="flex w-full min-w-0 items-baseline gap-2 rounded px-2 py-1 text-left text-xs hover:bg-gray-50 dark:hover:bg-white/5"
                >
                  <span className="shrink-0 text-crimson dark:text-crimson-light">
                    {t('stepDetails.step', { step: child.stepNo })}
                  </span>
                  <span className="min-w-0 flex-1 truncate text-gray-700 dark:text-gray-300">
                    {child.label}
                  </span>
                  <span className="shrink-0 text-gray-500 dark:text-gray-400">
                    {t(STATUS_LABEL[child.status])}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </DetailSection>
      ) : null}
      {step.ambiguity === 'duplicate_call' ? (
        <p role="note" className="text-[11px] text-amber-700 dark:text-amber-300">
          {t('stepDetails.duplicateCall')}
        </p>
      ) : null}
      {step.ambiguity === 'duplicate_result' ? (
        <p role="note" className="text-[11px] text-amber-700 dark:text-amber-300">
          {t('stepDetails.duplicateResultKept')}
        </p>
      ) : null}

      <DetailSection title={t('stepDetails.payload')} onOpen={() => onSelectTab('payload')}>
        {step.payloadValue !== undefined ? (
          <ValueBlock
            value={step.payloadValue}
            what={t('stepDetails.arguments')}
            maxHeight="max-h-40"
          />
        ) : step.payloadPreview ? (
          <TextBlock
            text={step.payloadPreview}
            what={t('stepDetails.preview')}
            maxHeight="max-h-40"
          />
        ) : (
          <EmptyNote>{t('stepDetails.noPayload')}</EmptyNote>
        )}
      </DetailSection>

      <DetailSection title={t('stepDetails.result')} onOpen={() => onSelectTab('result')}>
        {step.result ? (
          <>
            <TextBlock text={resultText} what={t('stepDetails.result')} maxHeight="max-h-40" />
            <TruncationNote payload={resultEvents[0]?.payload ?? {}} />
          </>
        ) : (
          <ResultState step={step} />
        )}
      </DetailSection>

      <DetailSection title={t('stepDetails.schema')} onOpen={() => onSelectTab('schema')}>
        <p className="text-[12px] text-gray-800 dark:text-gray-200">
          <span className="font-mono">{step.toolName ?? step.label}</span>
          <span className="text-gray-400 dark:text-gray-500">
            {' · '}
            {t('stepDetails.noDescription')}
          </span>
        </p>
        <EmptyNote>{t('stepDetails.noSchema')}</EmptyNote>
      </DetailSection>

      <DetailSection title={t('stepDetails.timing')} onOpen={() => onSelectTab('timing')}>
        {timingRows}
      </DetailSection>
    </TabPanel>
  );
}
