'use client';

// The right-hand inspector: one assistant message, one tool call, or one turn.

import { useEffect, useMemo, useRef, useState, type Ref } from 'react';

import { useT } from '@/components/providers';
import { getAgentAttemptTelemetry, type AgentJobApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';

import { AssistantStepDetails } from './AssistantStepDetails';
import { HarnessDetails } from './HarnessDetails';
import { HiddenStepNotes } from './HiddenStepNotes';
import {
  DetailRow,
  DetailRows,
  EmptyNote,
  STATUS_LABEL,
  StoredRecord,
  TabPanel,
  StepTabs,
  TruncationNote,
  ValueBlock,
  recordedAt,
} from './StepDetailParts';
import { useAttemptNumbers } from '../job-detail/attemptNumbers';
import { RunDetails, turnAttemptNumbers } from './RunDetails';
import { isSetupStep, SetupStepDetails } from './SetupStepDetails';
import { StepLinkButton } from './StepLinkButton';
import { ToolStepDetails } from './ToolStepDetails';
import type { ToolCallTelemetry } from './ToolTimingTab';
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
import { runStart } from './sandboxSetup';
import type { StoredEvent, TrajectoryStep } from './trajectorySteps';
import { stepLabel } from './trajectoryStepText';
import type { StepFilter } from './trajectoryNavigation';
import type { AgentJob } from '../types';
import { Markdown } from '@/components/ui/Markdown';
import '@/lib/i18n/dictionaries/trajectory';

/**
 * The sandbox's own measurement of the selected call. Without one, the Timing tab falls back to
 * the stored event times. A call id the attempt measured more than once names no single
 * measurement, so none is reported.
 */
function useToolCallTelemetry(
  jobId: string,
  attemptId: number,
  callId: string,
  enabled: boolean,
): ToolCallTelemetry | null {
  const key = enabled && callId ? `${jobId}:${attemptId}:${callId}` : null;
  const [loaded, setLoaded] = useState<{ key: string; value: ToolCallTelemetry | null } | null>(
    null,
  );

  useEffect(() => {
    if (key === null) return undefined;
    const controller = new AbortController();
    getAgentAttemptTelemetry(jobId, attemptId, controller.signal)
      .then((data) => {
        if (controller.signal.aborted || data.attempt_id !== attemptId) return;
        const matches = (data.resources?.tool_calls ?? []).filter(
          (call) => call.tool_use_id === callId,
        );
        const match = matches.length === 1 ? matches[0] : undefined;
        if (!match) {
          setLoaded({ key, value: null });
          return;
        }
        setLoaded({
          key,
          value: {
            timingSource: match.timing_source === 'exact' ? 'exact' : 'message',
            durationMs: match.duration_ms,
          },
        });
      })
      .catch(() => {
        if (!controller.signal.aborted) setLoaded({ key, value: null });
      });
    return () => controller.abort();
  }, [attemptId, callId, jobId, key]);

  return loaded?.key === key ? loaded.value : null;
}

/** What the page knows of the run that recorded an event step. */
interface StepRun {
  /** The attempt's number within its turn. Without one, the attempt is called by its id. */
  attemptNo?: number;
  /** When the turn's newest run started. */
  startedAt?: string | null;
  /** Why the turn's run failed or was stopped. */
  failureNote?: string;
}

function useStepRun(
  step: TrajectoryStep | undefined,
  jobs: AgentJobApi[],
  currentJob: AgentJob,
): StepRun {
  const t = useT();
  const numbers = useAttemptNumbers();
  if (!step) return {};
  const record = jobs.find((job) => job.id === step.jobId);
  const loaded = currentJob.id === step.jobId ? currentJob : null;
  return {
    attemptNo: turnAttemptNumbers(record, loaded, numbers.get(step.jobId)).get(step.attemptId),
    startedAt: runStart(step.jobId, jobs, currentJob),
    failureNote: runFacts(record, loaded, t).failureNote,
  };
}

/** What the step is and where: a record listed without a number says only its run. */
function stepHeading(t: Translator, step: TrajectoryStep): string {
  const place = { kind: t(`stepDetails.kind.${step.kind}`), turn: step.turnNo };
  return step.diagnostic
    ? t('stepDetails.headingUnnumbered', place)
    : t('stepDetails.heading', { ...place, step: step.stepNo });
}

/** A session start whose runtime reported no harness, as pi's never does. */
function reportsNoHarness(step: TrajectoryStep): boolean {
  const event = step.sourceEvents[0];
  return (
    event?.event_type === 'lifecycle' &&
    event.payload?.phase === 'init' &&
    event.payload.harness === undefined
  );
}

function EventStepDetails({
  step,
  tab,
  idPrefix,
  run,
}: {
  step: TrajectoryStep;
  tab: EventTab;
  idPrefix: string;
  run: StepRun;
}) {
  const t = useT();
  const payload = step.sourceEvents[0]?.payload ?? {};
  if (tab === 'raw') {
    return (
      <TabPanel idPrefix={idPrefix} tab="raw">
        {step.kind === 'user' && step.sourceEvents.length === 0 ? (
          <>
            <p className="text-[12px] text-secondary">{t('stepDetails.inputOnTurn')}</p>
            <ValueBlock
              value={{ job_id: step.jobId, task_prompt: step.inputText }}
              what={t('stepDetails.userInput')}
            />
          </>
        ) : null}
        <TruncationNote payload={payload} />
        <div className="space-y-1.5">
          {step.sourceEvents.map((event) => (
            <StoredRecord
              key={event.id}
              title={`#${event.id} · ${event.event_type} · seq ${event.seq} · attempt ${event.attempt_id}`}
              event={event}
            />
          ))}
        </div>
      </TabPanel>
    );
  }
  if (isSetupStep(step)) {
    return <SetupStepDetails {...{ step, idPrefix, ...run }} />;
  }
  return (
    <TabPanel idPrefix={idPrefix} tab="summary">
      <DetailRows>
        <DetailRow label={t('stepDetails.eventType')}>
          <span className="font-mono">
            {step.kind === 'user'
              ? t('stepDetails.userInput')
              : (step.sourceEvents[0]?.event_type ?? stepLabel(t, step))}
          </span>
        </DetailRow>
        <DetailRow
          label={t('stepDetails.status')}
          tone={step.status === 'failed' ? 'error' : 'muted'}
        >
          {t(STATUS_LABEL[step.status])}
        </DetailRow>
        <DetailRow label={t('stepDetails.recordedAt')}>{recordedAt(step.at, t)}</DetailRow>
        {step.kind !== 'user' ? (
          <>
            <DetailRow label={t('stepDetails.seq')}>
              {step.sourceEvents[0]?.seq ?? t('stepDetails.notRecorded')}
            </DetailRow>
            {run.attemptNo === undefined ? (
              <DetailRow label={t('stepDetails.attemptId')}>{step.attemptId}</DetailRow>
            ) : (
              <DetailRow label={t('stepDetails.attempt')}>{run.attemptNo}</DetailRow>
            )}
          </>
        ) : null}
      </DetailRows>
      <TruncationNote payload={payload} />
      {reportsNoHarness(step) ? (
        <p className="text-[12px] text-secondary">{t('stepDetails.initWithoutHarness')}</p>
      ) : null}
      {step.kind === 'user' ? (
        <Markdown text={step.inputText ?? ''} />
      ) : (
        <ValueBlock value={payload} what={t('stepDetails.payload')} />
      )}
    </TabPanel>
  );
}

export function TrajectoryInspector({
  selection,
  steps,
  events,
  eventsLoading,
  eventsFailed,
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
  events: StoredEvent[];
  /** The page is still reading the events, or could not read them all. */
  eventsLoading?: boolean;
  eventsFailed?: boolean;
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

  const byKey = useMemo(() => new Map(steps.map((step) => [step.key, step])), [steps]);
  const step = selection.kind === 'step' ? byKey.get(selection.stepKey) : undefined;
  const stepRun = useStepRun(step, jobs, currentJob);
  const toolStep = step?.kind === 'tool' ? step : undefined;
  const telemetry = useToolCallTelemetry(
    toolStep?.jobId ?? '',
    toolStep?.attemptId ?? 0,
    toolStep?.callId ?? '',
    Boolean(toolStep && toolStep.status !== 'not_recorded'),
  );

  if (selection.kind === 'run') {
    const threadJob = jobs.find((item) => item.id === selection.jobId);
    const turnNo = selection.turnNo || threadJob?.turn_no || currentJob.turnNo;
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <header className="flex items-start gap-2 border-b border-gray-200 px-4 py-3 dark:border-white/10">
          <div className="min-w-0 flex-1">
            <p className="text-[12px] font-medium text-muted">
              {t('stepDetails.runTurn', { turn: turnNo })}
            </p>
            <h2 className="truncate text-[13px] font-semibold text-gray-900 dark:text-gray-50">
              {t('stepDetails.runDetails')}
            </h2>
          </div>
          <CloseButton buttonRef={closeButtonRef} onClose={onClose} />
        </header>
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
          {...{ events, eventsLoading, eventsFailed }}
          onOpenGitDiff={onOpenGitDiff}
        />
      </div>
    );
  }

  if (!step) {
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <header className="flex items-start gap-2 border-b border-gray-200 px-4 py-3 dark:border-white/10">
          <h2 className="min-w-0 flex-1 text-[13px] font-semibold text-gray-900 dark:text-gray-50">
            {t('stepDetails.title')}
          </h2>
          <CloseButton buttonRef={closeButtonRef} onClose={onClose} />
        </header>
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
      <header className="flex items-start gap-2 border-b border-gray-200 px-4 py-3 dark:border-white/10">
        <div className="min-w-0 flex-1">
          <p className="text-[12px] font-medium text-muted">{stepHeading(t, step)}</p>
          <h2 className="truncate text-[13px] font-semibold text-gray-900 dark:text-gray-50">
            {stepLabel(t, step)}
          </h2>
        </div>
        <StepLinkButton step={step} />
        <CloseButton buttonRef={closeButtonRef} onClose={onClose} />
      </header>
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
          telemetry={telemetry}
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
          run={stepRun}
        />
      )}
    </div>
  );
}

function CloseButton({
  buttonRef,
  onClose,
}: {
  buttonRef: Ref<HTMLButtonElement>;
  onClose: () => void;
}) {
  const t = useT();
  return (
    <button
      ref={buttonRef}
      type="button"
      onClick={onClose}
      // The page moves focus here when a step is picked, and finds it by this marker: the label is
      // in the reader's language.
      data-inspector-close=""
      aria-label={t('stepDetails.close')}
      title={t('stepDetails.closeTitle')}
      className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted ui-press hover:bg-gray-100 hover:text-gray-900 dark:hover:bg-white/10 dark:hover:text-gray-100"
    >
      <svg
        aria-hidden="true"
        className="h-4 w-4"
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={1.8}
      >
        <path strokeLinecap="round" strokeLinejoin="round" d="M6 6l12 12M18 6L6 18" />
      </svg>
    </button>
  );
}
