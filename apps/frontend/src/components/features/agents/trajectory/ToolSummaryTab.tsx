'use client';

// The tool detail's Summary tab: where the call sits and its status, what it
// did and what a subagent it started returned, then the other tabs in short.

import { useT } from '@/components/providers';

import { DelegationReplyDetails, ToolActivityDetails } from '../conversation/ToolActivityDetails';
import {
  parseToolActivity,
  recordedDelegationReply,
  type ToolActivity,
} from '../conversation/toolActivity';
import {
  recordedExitCode,
  recordedStderr,
  withoutExitLine,
  type ToolCallReading,
} from '../conversation/toolCallReading';
import { OutputTail, ToolCallReadingDetails } from '../conversation/ToolCallReadingView';
import { isRecord, isTruncatedPayload } from './payload';
import {
  DetailRow,
  DetailRows,
  DetailSection,
  EmptyNote,
  STATUS_LABEL,
  TextBlock,
  TruncationNote,
  ValueBlock,
} from './StepDetailParts';
import { ResultState } from './ToolResultTab';
import { ToolTimingRows, type ToolCallTelemetry } from './ToolTimingTab';
import { delegationResultState, resultEmptyText, stripAnsi } from './toolStepResult';
import type { ToolTab } from './trajectoryInspectorTabs';
import type { StoredEvent, TrajectoryStep } from './trajectorySteps';
import { stepLabel } from './trajectoryStepText';
import { stepReading } from './toolStepReading';

type PreviewProps = {
  step: TrajectoryStep;
  /**
   * The summary already reads the call above (a command, a file, a task):
   * its arguments as JSON again would only repeat it. The Payload tab keeps them.
   */
  described?: boolean;
  /** The step's stored `tool_result` events. */
  resultEvents: StoredEvent[];
  telemetry?: ToolCallTelemetry | null;
  exactTiming: boolean;
  onSelectTab: (tab: ToolTab) => void;
};

/** The arguments each reading puts in words above the previews. */
const READ_KEYS: Record<ToolCallReading['kind'], readonly string[]> = {
  command: ['command', 'cmd', 'description'],
  read: ['file_path', 'path', 'filePath', 'offset', 'limit'],
  change: ['file_path', 'path', 'filePath', 'old_string', 'new_string', 'content', 'edits'],
};
const TASK_KEYS = [
  'todos',
  'tasks',
  'plan',
  'explanation',
  'subject',
  'description',
  'activeForm',
  'taskId',
  'task_id',
  'id',
  'status',
];

/**
 * Whether the summary already reads every argument a call recorded, so its
 * JSON preview would only repeat it. An argument the reading leaves out, such
 * as a command's timeout or an edit's replace_all, keeps the preview.
 */
function readsEveryArgument(
  input: unknown,
  reading: ToolCallReading | null,
  activity: ToolActivity | null,
): boolean {
  const keys = reading
    ? READ_KEYS[reading.kind]
    : activity?.kind === 'tasks' && activity.tasks.length
      ? TASK_KEYS
      : null;
  if (!keys || !isRecord(input)) return false;
  return Object.keys(input).every((key) => keys.includes(key));
}

/** The Payload, Result and Timing tabs in short, each under a heading that opens it. */
function TabPreviews({
  step,
  described,
  resultEvents,
  telemetry,
  exactTiming,
  onSelectTab,
}: PreviewProps) {
  const t = useT();
  const resultText = step.result ? stripAnsi(resultEmptyText(step, t)).text : '';
  // A command's result is read from its end, where it says how the command went,
  // after the exit code line its badge shows.
  const command = stepReading(step)?.kind === 'command' && step.result?.text.trim();
  const tail = command ? withoutExitLine(resultText, step.result?.isError) : '';
  return (
    <>
      {described ? null : (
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
      )}

      <DetailSection title={t('stepDetails.result')} onOpen={() => onSelectTab('result')}>
        {step.result ? (
          <>
            {tail.trim() ? (
              <OutputTail
                output={tail}
                stderr={
                  step.result.isError
                    ? recordedStderr(resultEvents[0]?.payload?.structured_output)
                    : undefined
                }
              />
            ) : (
              <TextBlock text={resultText} what={t('stepDetails.result')} maxHeight="max-h-40" />
            )}
            <TruncationNote payload={resultEvents[0]?.payload ?? {}} />
          </>
        ) : (
          <ResultState step={step} />
        )}
      </DetailSection>

      <DetailSection title={t('stepDetails.timing')} onOpen={() => onSelectTab('timing')}>
        <ToolTimingRows step={step} telemetry={telemetry} exactTiming={exactTiming} />
      </DetailSection>
    </>
  );
}

/** The Summary tab's content, for the panel that holds it. */
export function ToolSummaryTab({
  step,
  parent,
  delegatedSteps,
  resultEvents,
  telemetry,
  exactTiming,
  onSelectStep,
  onSelectTab,
}: PreviewProps & {
  parent?: TrajectoryStep;
  delegatedSteps: TrajectoryStep[];
  onSelectStep?: (key: string) => void;
}) {
  const t = useT();
  // The parsers read the name the call recorded, never a word shown on the page.
  const recordedName = step.toolName ?? 'tool';
  const activity = parseToolActivity(recordedName, step.payloadValue, step.mcpServer);
  const resultPayload = resultEvents[0]?.payload ?? {};
  const reading = stepReading(step);
  const reply = recordedDelegationReply({
    tool: recordedName,
    input: step.payloadValue,
    mcpServer: step.mcpServer,
    resultState: delegationResultState(step),
    output: step.result?.text,
    isError: step.result?.isError,
    structuredOutput: resultPayload.structured_output,
    outputTruncated: isTruncatedPayload(resultPayload),
  });

  return (
    <>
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
            <span className="text-muted">{t('stepDetails.notRecorded')}</span>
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
      {reading ? (
        <ToolCallReadingDetails
          reading={reading}
          exitCode={recordedExitCode(
            step.result?.exitCode,
            step.result?.text,
            step.result?.isError,
          )}
        />
      ) : null}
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
                    {stepLabel(t, child)}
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
        <p role="note" className="text-[12px] text-amber-700 dark:text-amber-300">
          {t('stepDetails.duplicateCall')}
        </p>
      ) : null}
      {step.ambiguity === 'duplicate_result' ? (
        <p role="note" className="text-[12px] text-amber-700 dark:text-amber-300">
          {t('stepDetails.duplicateResultKept')}
        </p>
      ) : null}

      <TabPreviews
        step={step}
        described={readsEveryArgument(step.payloadValue, reading, activity)}
        resultEvents={resultEvents}
        telemetry={telemetry}
        exactTiming={exactTiming}
        onSelectTab={onSelectTab}
      />
    </>
  );
}
