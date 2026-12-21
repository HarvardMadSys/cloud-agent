'use client';

// The assistant detail: what one native message produced.
//
// Everything here belongs to that message alone. Turn totals are deliberately
// absent — a per-turn number placed on one step reads as this step's cost, and
// the ledger already answers the per-turn question in Run details.

import { useT } from '@/components/providers';
import { Markdown } from '@/components/ui/Markdown';

import {
  DetailRow,
  DetailRows,
  DetailSection,
  EmptyNote,
  STATUS_LABEL,
  StoredRecord,
  TabPanel,
  TruncationNote,
  copyText,
  recordedCount,
} from './StepDetailParts';
import type { TrajectoryStep } from './trajectorySteps';
import { stepLabel } from './trajectoryStepText';
import { stepReading } from './toolStepReading';
import { ToolCallRowText } from '../conversation/ToolCallReadingView';

import type { AssistantTab } from './trajectoryInspectorTabs';

/** What a call ran on, as its trajectory row reads it. */
function ToolStepText({ step }: { step: TrajectoryStep }) {
  const reading = stepReading(step);
  return reading ? <ToolCallRowText reading={reading} /> : step.detail;
}

function ToolCallList({
  tools,
  onSelectStep,
}: {
  tools: TrajectoryStep[];
  onSelectStep?: (key: string) => void;
}) {
  const t = useT();
  if (tools.length === 0) return null;
  return (
    <ul className="space-y-1">
      {tools.map((tool) => (
        <li key={tool.key}>
          <button
            type="button"
            onClick={() => onSelectStep?.(tool.key)}
            className="flex w-full items-baseline gap-2 rounded border border-gray-200 px-2 py-1 text-left transition-colors hover:bg-gray-50 dark:border-white/10 dark:hover:bg-white/5"
          >
            <span className="shrink-0 font-medium text-gray-800 dark:text-gray-200">
              {stepLabel(t, tool)}
            </span>
            <span className="min-w-0 flex-1 truncate font-mono text-[12px] text-gray-500 dark:text-gray-400">
              <ToolStepText step={tool} />
            </span>
            {tool.status === 'failed' ? (
              <span className="shrink-0 text-[12px] text-rose-600 dark:text-rose-400">
                {t('stepDetails.state.failed')}
              </span>
            ) : null}
          </button>
        </li>
      ))}
    </ul>
  );
}

export function AssistantStepDetails({
  step,
  tab,
  tools,
  onSelectStep,
  onSelectTab,
}: {
  step: TrajectoryStep;
  tab: AssistantTab;
  tools: TrajectoryStep[];
  onSelectStep?: (key: string) => void;
  onSelectTab: (tab: AssistantTab) => void;
}) {
  const t = useT();
  const idPrefix = `step-${step.key}`;
  const blocks = step.blocks ?? [];
  const usage = step.usage;
  const hasContent = blocks.some((block) => block.text.trim().length > 0);
  const thinkingBlocks = blocks.filter((block) => block.type === 'thinking').length;

  if (tab === 'preview') {
    return (
      <TabPanel idPrefix={idPrefix} tab="preview">
        {blocks.map((block, index) =>
          block.type === 'thinking' ? (
            <details key={index} className="rounded border border-gray-200 dark:border-white/10">
              <summary className="cursor-pointer px-3 py-2 text-[12px] text-gray-500 dark:text-gray-400">
                {t('stepDetails.thinking')}
              </summary>
              <div className="border-t border-gray-100 px-3 py-2 text-[12px] leading-relaxed text-gray-700 dark:border-white/5 dark:text-gray-300">
                <Markdown text={block.text} />
              </div>
            </details>
          ) : (
            <div key={index} className="text-[13px] leading-relaxed">
              <Markdown text={block.text} />
            </div>
          ),
        )}
        {!hasContent && !tools.length ? (
          <EmptyNote>{t('stepDetails.noContentStep')}</EmptyNote>
        ) : null}
        {tools.length ? (
          <DetailSection title={t('stepDetails.toolCalls')}>
            <ToolCallList tools={tools} onSelectStep={onSelectStep} />
          </DetailSection>
        ) : null}
        <p className="text-[12px] text-muted">{t('stepDetails.storedNote')}</p>
      </TabPanel>
    );
  }

  if (tab === 'raw') {
    return (
      <TabPanel idPrefix={idPrefix} tab="raw">
        <div className="flex items-center justify-between gap-2">
          <p className="text-gray-500 dark:text-gray-400">
            {t(
              step.sourceEvents.length === 1
                ? 'stepDetails.composedOf.one'
                : 'stepDetails.composedOf.other',
              { count: step.sourceEvents.length },
            )}
          </p>
          <button
            type="button"
            onClick={() =>
              void copyText(
                step.sourceEvents.map((event) => JSON.stringify(event)).join('\n'),
                t('stepDetails.records'),
                t,
              )
            }
            className="rounded border border-gray-200 px-2 py-0.5 text-[12px] text-gray-500 hover:border-gray-300 hover:text-gray-900 dark:border-white/10 dark:text-gray-400 dark:hover:border-white/20 dark:hover:text-gray-100"
          >
            {t('stepDetails.copyAll')}
          </button>
        </div>
        <TruncationNote payload={step.sourceEvents[0]?.payload ?? {}} />
        <div className="space-y-1.5">
          {step.sourceEvents.map((event) => (
            <StoredRecord
              key={event.id}
              title={`#${event.id} · ${event.event_type} · seq ${event.seq} · attempt ${event.attempt_id}`}
              event={event}
            />
          ))}
        </div>
        <p className="text-[12px] text-muted">{t('stepDetails.rawNote')}</p>
      </TabPanel>
    );
  }

  return (
    <TabPanel idPrefix={idPrefix} tab="summary">
      <DetailRows>
        <DetailRow label={t('stepDetails.source')}>
          {step.nativeMessageId || step.nativeItemId ? (
            <span className="font-mono">{step.nativeMessageId ?? step.nativeItemId}</span>
          ) : (
            <span className="text-muted">{t('stepDetails.notRecorded')}</span>
          )}
        </DetailRow>
        <DetailRow
          label={t('stepDetails.status')}
          tone={
            step.status === 'failed' ? 'error' : step.status === 'completed' ? 'default' : 'muted'
          }
        >
          {t(STATUS_LABEL[step.status])}
        </DetailRow>
        <DetailRow label={t('stepDetails.outputTokens')}>
          {recordedCount(usage?.outputTokens, t)}
        </DetailRow>
        {usage?.reasoningTokens != null ? (
          <DetailRow label={t('stepDetails.reasoningTokens')}>
            {recordedCount(usage.reasoningTokens, t)}
          </DetailRow>
        ) : null}
        {usage?.contentTokens != null ? (
          <DetailRow label={t('stepDetails.contentTokens')}>
            {recordedCount(usage.contentTokens, t)}
          </DetailRow>
        ) : null}
        <DetailRow label={t('stepDetails.usageSource')}>{t('stepDetails.runtimeReport')}</DetailRow>
      </DetailRows>

      <DetailSection title={t('stepDetails.preview')} onOpen={() => onSelectTab('preview')}>
        {hasContent ? (
          <div className="max-h-40 overflow-hidden text-[12px] leading-relaxed text-gray-700 dark:text-gray-300">
            <Markdown text={blocks.find((block) => block.type === 'text')?.text ?? ''} />
          </div>
        ) : !tools.length ? (
          <EmptyNote>{t('stepDetails.noContent')}</EmptyNote>
        ) : null}
        {thinkingBlocks > 0 ? (
          <p className="text-[12px] text-muted">
            {t(
              thinkingBlocks === 1
                ? 'stepDetails.thinkingBlocks.one'
                : 'stepDetails.thinkingBlocks.other',
              { count: thinkingBlocks },
            )}
          </p>
        ) : null}
        <ToolCallList tools={tools} onSelectStep={onSelectStep} />
      </DetailSection>
    </TabPanel>
  );
}
