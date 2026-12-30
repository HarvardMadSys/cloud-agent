'use client';

// What one answer of the model produced. Turn totals are deliberately absent: a per-turn number
// placed on one step reads as this step's cost.

import { Disclosure } from '@/components/ui/Disclosure';
import { useT } from '@/components/providers';
import { Markdown } from '@/components/ui/Markdown';
import { Fact, Facts } from '@/components/ui/Facts';

import {
  DetailSection,
  EmptyNote,
  NamedStep,
  RawStep,
  recordedCount,
  STATUS_LABEL,
  TabPanel,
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
        <NamedStep
          key={tool.key}
          name={stepLabel(t, tool)}
          state={tool.status === 'failed' ? t('stepDetails.state.failed') : undefined}
          failed={tool.status === 'failed'}
          onOpen={() => onSelectStep?.(tool.key)}
        >
          <span className="font-mono">
            <ToolStepText step={tool} />
          </span>
        </NamedStep>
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
  const texts = blocks.filter((block) => block.type === 'text');
  const thinkingBlocks = blocks.filter((block) => block.type === 'thinking').length;

  if (tab === 'preview') {
    return (
      <TabPanel idPrefix={idPrefix} tab="preview">
        {blocks.map((block, index) =>
          block.type === 'thinking' ? (
            <Disclosure
              key={index}
              row
              className="rounded border border-border"
              summary={t('stepDetails.thinking')}
              summaryClassName="text-[12px] text-secondary"
              bodyClassName="border-t border-border/60 px-3 py-2 text-[12px] leading-relaxed text-secondary"
            >
              <Markdown text={block.text} />
            </Disclosure>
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
      </TabPanel>
    );
  }

  if (tab === 'raw') {
    return (
      <TabPanel idPrefix={idPrefix} tab="raw">
        <RawStep step={step} />
      </TabPanel>
    );
  }

  return (
    <TabPanel idPrefix={idPrefix} tab="summary">
      <Facts look="small">
        <Fact label={t('stepDetails.source')}>
          {step.messageId ? (
            <span className="font-mono">{step.messageId}</span>
          ) : (
            <span className="text-muted">{t('stepDetails.notRecorded')}</span>
          )}
        </Fact>
        <Fact
          label={t('stepDetails.status')}
          tone={
            step.status === 'failed' ? 'error' : step.status === 'completed' ? 'default' : 'muted'
          }
        >
          {t(STATUS_LABEL[step.status])}
        </Fact>
        <Fact label={t('stepDetails.outputTokens')}>{recordedCount(usage?.outputTokens, t)}</Fact>
        {usage?.reasoningTokens != null ? (
          <Fact label={t('stepDetails.reasoningTokens')}>
            {recordedCount(usage.reasoningTokens, t)}
          </Fact>
        ) : null}
        <Fact label={t('stepDetails.usageSource')}>{t('stepDetails.runtimeReport')}</Fact>
      </Facts>

      <DetailSection title={t('stepDetails.preview')} onOpen={() => onSelectTab('preview')}>
        {texts.length > 0 ? (
          <div className="max-h-40 space-y-2 overflow-hidden text-[12px] leading-relaxed text-secondary">
            {texts.map(({ text }, index) => (
              <Markdown key={index} text={text} />
            ))}
          </div>
        ) : !hasContent && !tools.length ? (
          <EmptyNote>{t('stepDetails.noContent')}</EmptyNote>
        ) : null}
        {thinkingBlocks > 0 ? (
          <p className="text-[12px] text-secondary">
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
