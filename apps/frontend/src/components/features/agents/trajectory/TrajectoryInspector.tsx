'use client';

// The right-hand inspector: one assistant message, one tool call, or one turn.

import { useEffect, useMemo, useRef } from 'react';

import { useT } from '@/components/providers';
import type { AgentJobApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import type { ToldSpan } from '@/lib/trajectory/spans';
import { attemptsOf, type Trajectory } from '@/lib/trajectory/trajectory';

import { AssistantStepDetails } from './AssistantStepDetails';
import { HarnessDetails } from './HarnessDetails';
import { HiddenStepNotes } from './HiddenStepNotes';
import {
  EmptyNote,
  RawStep,
  STATUS_LABEL,
  StepTabs,
  TabPanel,
  TextBlock,
  TruncationNote,
  ValueBlock,
  recordedAt,
} from './StepDetailParts';
import { readableValue } from '../adapt/events';
import { RunDetails } from './RunDetails';
import { isSetupStep, SetupStepDetails } from './SetupStepDetails';
import { StepLinkButton } from './StepLinkButton';
import { ToolStepDetails } from './ToolStepDetails';
import {
  RUN_TABS,
  normalizeStepTab,
  tabsForStep,
  type AssistantTab,
  type EventTab,
  type InspectorSelection,
  type RunTab,
  type StepTab,
  type ToolTab,
} from './trajectoryInspectorTabs';
import { runFacts } from './runFacts';
import type { TrajectoryStep } from './trajectorySteps';
import { stepLabel } from './trajectoryStepText';
import type { StepFilter } from './trajectoryNavigation';
import type { AgentJob } from '../types';
import { Markdown } from '@/components/ui/Markdown';
import { Fact, Facts } from '@/components/ui/Facts';
import { PaneHeader } from '@/components/ui/PaneHeader';
import '@/lib/i18n/dictionaries/trajectory';

/** What the step is and where: a record listed without a number says only its run. */
function stepHeading(t: Translator, step: TrajectoryStep): string {
  const place = { kind: t(`stepDetails.kind.${step.kind}`), turn: step.turnNo };
  return step.diagnostic
    ? t('stepDetails.headingUnnumbered', place)
    : t('stepDetails.heading', { ...place, step: step.stepNo });
}

/** A session start whose runtime reported no harness, as pi's never does. */
function reportsNoHarness({ spans: [span] }: TrajectoryStep): boolean {
  return span?.name === 'init' && span.data.harness === undefined;
}

/** What an event said: its words, then the rest by name. */
function EventContent({ span: { output, data } }: { span: ToldSpan }) {
  const t = useT();
  const words = readableValue(output);
  const named = Object.keys(data).length > 0;
  return (
    <>
      {words || !named ? <TextBlock text={words} what={t('stepDetails.payload')} /> : null}
      {named ? <ValueBlock value={data} what={t('stepDetails.payload')} /> : null}
    </>
  );
}

function EventStepDetails({
  step,
  tab,
  idPrefix,
  failureNote,
}: {
  step: TrajectoryStep;
  tab: EventTab;
  idPrefix: string;
  /** Why the turn's run failed or was stopped. */
  failureNote?: string;
}) {
  const t = useT();
  // A turn's prompt is recorded on the turn, and has none.
  const span: ToldSpan | undefined = step.spans[0];
  if (tab === 'raw') {
    return (
      <TabPanel idPrefix={idPrefix} tab="raw">
        {span ? (
          <RawStep step={step} />
        ) : (
          <ValueBlock
            value={{ job_id: step.jobId, task_prompt: step.inputText }}
            what={t('stepDetails.userInput')}
          />
        )}
      </TabPanel>
    );
  }
  if (isSetupStep(step)) {
    return <SetupStepDetails {...{ step, idPrefix, failureNote }} />;
  }
  return (
    <TabPanel idPrefix={idPrefix} tab="summary">
      <Facts look="small">
        <Fact label={t('stepDetails.eventType')}>
          <span className="font-mono">
            {step.kind === 'user' ? t('stepDetails.userInput') : (span?.name ?? stepLabel(t, step))}
          </span>
        </Fact>
        <Fact label={t('stepDetails.status')} tone={step.status === 'failed' ? 'error' : 'muted'}>
          {t(STATUS_LABEL[step.status])}
        </Fact>
        <Fact label={t('stepDetails.recordedAt')}>{recordedAt(step.at, t)}</Fact>
        {step.kind !== 'user' ? (
          <>
            <Fact label={t('stepDetails.span')}>{span?.no}</Fact>
            <Fact label={t('stepDetails.attempt')}>{step.attemptNo}</Fact>
          </>
        ) : null}
      </Facts>
      <TruncationNote cut={step.truncated} />
      {reportsNoHarness(step) ? (
        <p className="text-[12px] text-secondary">{t('stepDetails.initWithoutHarness')}</p>
      ) : null}
      {step.kind === 'user' ? (
        <Markdown text={step.inputText ?? ''} />
      ) : span ? (
        <EventContent span={span} />
      ) : null}
    </TabPanel>
  );
}

export function TrajectoryInspector({
  selection,
  steps,
  trajectory,
  loading,
  failed,
  jobs,
  currentJob,
  query,
  onClearQuery,
  filter,
  onClearFilter,
  onSelectTab,
  onSelectStep,
  onClose,
  onOpenGitDiff,
}: {
  selection: InspectorSelection;
  steps: TrajectoryStep[];
  trajectory: Trajectory;
  /** The page is still reading the trajectory, or could not read all of it. */
  loading?: boolean;
  failed?: boolean;
  jobs: AgentJobApi[];
  currentJob: AgentJob;
  /** The live search, so the panel can say when it hides the selected step. */
  query: string;
  onClearQuery: () => void;
  /** The list's filter chip, so the panel can say when it hides the selected step. */
  filter: StepFilter | null;
  onClearFilter: () => void;
  onSelectTab: (tab: StepTab | RunTab) => void;
  onSelectStep: (key: string) => void;
  onClose: () => void;
  onOpenGitDiff: () => void;
}) {
  const t = useT();
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  useEffect(() => closeButtonRef.current?.focus(), []);
  const close = {
    ref: closeButtonRef,
    // The page moves focus here when a step is picked, and finds it by this marker: the label is
    // in the reader's language.
    'data-inspector-close': '',
    label: t('stepDetails.close'),
    // Not a `tip`: it would show at that focus, and take the next Escape for itself.
    title: t('stepDetails.closeTitle'),
    onClick: onClose,
  };

  const byKey = useMemo(() => new Map(steps.map((step) => [step.key, step])), [steps]);
  const step = selection.kind === 'step' ? byKey.get(selection.stepKey) : undefined;

  if (selection.kind === 'run') {
    const threadJob = jobs.find((item) => item.id === selection.jobId);
    const turnNo = selection.turnNo || threadJob?.turn_no || currentJob.turnNo;
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <PaneHeader
          eyebrow={t('stepDetails.runTurn', { turn: turnNo })}
          title={t('stepDetails.runDetails')}
          close={close}
        />
        <StepTabs
          idPrefix={`run-${selection.jobId}`}
          tabs={RUN_TABS}
          active={selection.tab}
          onSelect={(tab) => onSelectTab(tab)}
        />
        <RunDetails
          jobId={selection.jobId}
          turnNo={turnNo}
          tab={selection.tab}
          job={threadJob}
          fallback={currentJob}
          attempts={attemptsOf(trajectory, selection.jobId)}
          {...{ loading, failed }}
          onSelectTab={onSelectTab}
          onOpenGitDiff={onOpenGitDiff}
        />
      </div>
    );
  }

  if (!step) {
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <PaneHeader title={t('stepDetails.title')} close={close} />
        <div className="p-4">
          <EmptyNote>{t('stepDetails.gone')}</EmptyNote>
        </div>
      </div>
    );
  }

  const idPrefix = `step-${step.key}`;
  const activeTab = normalizeStepTab(step, selection.tab);
  const tools = (step.toolKeys ?? [])
    .map((key) => byKey.get(key))
    .filter((item): item is TrajectoryStep => Boolean(item));
  const parent = step.parentKey ? byKey.get(step.parentKey) : undefined;
  const delegationParent = step.delegationParentKey
    ? byKey.get(step.delegationParentKey)
    : undefined;
  const delegatedSteps = (step.delegatedKeys ?? [])
    .map((key) => byKey.get(key))
    .filter((item): item is TrajectoryStep => Boolean(item));

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PaneHeader
        eyebrow={stepHeading(t, step)}
        title={stepLabel(t, step)}
        actions={<StepLinkButton step={step} />}
        close={close}
      />
      <HiddenStepNotes
        step={step}
        query={query}
        filter={filter}
        onClearQuery={onClearQuery}
        onClearFilter={onClearFilter}
        focusAfter={closeButtonRef}
      />
      <StepTabs
        idPrefix={idPrefix}
        tabs={tabsForStep(step)}
        active={activeTab}
        onSelect={(tab) => onSelectTab(tab)}
      />
      {delegationParent ? (
        <p className="border-b border-gray-100 px-4 py-2 text-xs text-secondary dark:border-white/5">
          {t('stepDetails.delegatedBy')}{' '}
          <button
            type="button"
            onClick={() => onSelectStep(delegationParent.key)}
            className="ui-link"
          >
            {t('stepDetails.toolStep', {
              tool: delegationParent.toolName ?? stepLabel(t, delegationParent),
              step: delegationParent.stepNo,
            })}
          </button>
        </p>
      ) : null}
      {step.kind === 'assistant' ? (
        <AssistantStepDetails
          step={step}
          tab={activeTab as AssistantTab}
          tools={tools}
          onSelectStep={onSelectStep}
          onSelectTab={(tab) => onSelectTab(tab)}
        />
      ) : step.kind === 'tool' ? (
        <ToolStepDetails
          step={step}
          tab={activeTab as ToolTab}
          parent={parent}
          delegatedSteps={delegatedSteps}
          onSelectStep={onSelectStep}
          onSelectTab={(tab) => onSelectTab(tab)}
        />
      ) : activeTab === 'systemPrompt' || activeTab === 'tools' ? (
        <HarnessDetails step={step} tab={activeTab} />
      ) : (
        <EventStepDetails
          step={step}
          tab={activeTab as EventTab}
          idPrefix={idPrefix}
          failureNote={
            runFacts(
              jobs.find((job) => job.id === step.jobId),
              currentJob.id === step.jobId ? currentJob : null,
              t,
            ).failureNote
          }
        />
      )}
    </div>
  );
}
