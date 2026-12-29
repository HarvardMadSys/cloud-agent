'use client';

import { useT } from '@/components/providers';
import { Fact, Facts } from '@/components/ui/Facts';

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
import { isRecord } from '@/lib/record';
import {
  DetailSection,
  EmptyNote,
  STATUS_LABEL,
  TextBlock,
  TruncationNote,
  ValueBlock,
} from './StepDetailParts';
import { ResultState } from './ToolResultTab';
import { ToolTimingRows } from './ToolTimingTab';
import { stripAnsi } from './ansi';
import { delegationResultState, resultEmptyText } from './toolStepResult';
import type { ToolTab } from './trajectoryInspectorTabs';
import type { TrajectoryStep } from './trajectorySteps';
import { stepLabel } from './trajectoryStepText';
import { stepReading } from './toolStepReading';

type PreviewProps = {
  step: TrajectoryStep;
  /** The summary already reads the call above, so its arguments as JSON would only repeat it. */
  described?: boolean;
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
 * Whether the summary already reads every argument a call recorded. One the reading leaves out,
 * such as a command's timeout, keeps the JSON preview.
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
function TabPreviews({ step, described, onSelectTab }: PreviewProps) {
  const t = useT();
  const resultText = step.result ? stripAnsi(resultEmptyText(step, t)) : '';
  // A command's result is read from its end, where it says how the command went.
  const command = stepReading(step)?.kind === 'command' && step.result?.text.trim();
  const tail = command ? withoutExitLine(resultText, step.result?.isError) : '';
  return (
    <>
      {described ? null : (
        <DetailSection title={t('stepDetails.payload')} onOpen={() => onSelectTab('payload')}>
          {step.payloadValue !== undefined ? (
            <ValueBlock value={step.payloadValue} what={t('stepDetails.arguments')} height="sm" />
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
                    ? recordedStderr(step.spans[0].data.structured_output)
                    : undefined
                }
              />
            ) : (
              <TextBlock text={resultText} what={t('stepDetails.result')} height="sm" />
            )}
            <TruncationNote cut={step.spans[0].facts.output_truncated} />
          </>
        ) : (
          <ResultState step={step} />
        )}
      </DetailSection>

      <DetailSection title={t('stepDetails.timing')} onOpen={() => onSelectTab('timing')}>
        <ToolTimingRows step={step} />
      </DetailSection>
    </>
  );
}

export function ToolSummaryTab({
  step,
  parent,
  delegatedSteps,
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
  const [{ data, facts }] = step.spans;
  const reading = stepReading(step);
  const reply = recordedDelegationReply({
    tool: recordedName,
    input: step.payloadValue,
    mcpServer: step.mcpServer,
    resultState: delegationResultState(step),
    output: step.result?.text,
    isError: step.result?.isError,
    structuredOutput: data.structured_output,
    outputTruncated: facts.output_truncated,
  });

  return (
    <>
      <Facts look="small">
        <Fact label={t('stepDetails.hierarchy')}>
          {parent && onSelectStep ? (
            <button
              type="button"
              onClick={() => onSelectStep(parent.key)}
              className="text-left ui-link"
            >
              {t('stepDetails.assistantMessage')}
            </button>
          ) : (
            <span className="text-muted">{t('stepDetails.notRecorded')}</span>
          )}
        </Fact>
        <Fact
          label={t('stepDetails.status')}
          tone={
            step.status === 'failed' ? 'error' : step.status === 'waiting' ? 'muted' : 'default'
          }
        >
          {t(STATUS_LABEL[step.status])}
        </Fact>
      </Facts>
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
                  <span className="shrink-0 font-medium text-foreground">
                    {t('stepDetails.step', { step: child.stepNo })}
                  </span>
                  <span className="min-w-0 flex-1 truncate text-gray-700 dark:text-gray-300">
                    {stepLabel(t, child)}
                  </span>
                  <span className="shrink-0 text-secondary">{t(STATUS_LABEL[child.status])}</span>
                </button>
              </li>
            ))}
          </ul>
        </DetailSection>
      ) : null}

      <TabPreviews
        step={step}
        described={readsEveryArgument(step.payloadValue, reading, activity)}
        onSelectTab={onSelectTab}
      />
    </>
  );
}
