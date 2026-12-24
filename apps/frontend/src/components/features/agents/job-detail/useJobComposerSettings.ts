'use client';

import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { type AgentConfigApi, type AgentJobApi } from '@/lib/api/agents';
import { useEffect, useMemo, useState } from 'react';
import type { InheritedModel } from '../composer/ConversationComposer';
import { effortFits, effortOffer } from '../composer/effort';
import {
  choiceLabel,
  isModelUnavailable,
  rewriteSource,
  turnChoice,
  turnModelPicker,
  type ModelChoice,
} from '../composer/modelSource';
import type { AgentJob } from '../types';
import { useComposerConfig } from '../composer/useComposerConfig';

/**
 * What a follow-up inherits when it names nothing: the thread's newest turn, when that is later
 * than the turn on screen, else the turn on screen.
 */
export function inheritedFrom(parentTurn: AgentJobApi | undefined, job: AgentJob): InheritedModel {
  if (!parentTurn) {
    return {
      model: job.model,
      modelConnectionId: job.modelConnectionId ?? null,
      reasoningEffort: job.reasoningEffort,
    };
  }
  return {
    model: parentTurn.model,
    modelConnectionId: parentTurn.model_connection_id ?? null,
    reasoningEffort: parentTurn.reasoning_effort ?? undefined,
  };
}

/**
 * Load deployment options, and the model and effort the next message runs on: the owner's pick, or
 * the `inherited` turn's.
 */
export function useJobComposerSettings(job: AgentJob, inherited: InheritedModel) {
  const t = useT();
  const threadId = job.threadId;
  const [config, setConfig] = useState<AgentConfigApi | null>(null);
  // The model and effort the owner picked; `null` inherits the latest turn's.
  const [chosenModel, setChosenModel] = useState<ModelChoice | null>(null);
  const [chosenEffort, setChosenEffort] = useState<string | null>(null);
  // Unsent choices belong to the conversation, also when a PR action advances it to another turn.
  useEffect(() => {
    setChosenModel(null);
    setChosenEffort(null);
  }, [threadId]);
  const { model: inheritedModel, modelConnectionId: inheritedSource } = inherited;
  const inheritedChoice = useMemo(
    () => turnChoice({ model: inheritedModel, modelConnectionId: inheritedSource }),
    [inheritedModel, inheritedSource],
  );
  const choice = chosenModel ?? inheritedChoice;
  // Every task's page mounts this, so an answer moments old is taken as it is.
  const { refreshing } = useComposerConfig(
    setConfig,
    () => setConfig(null),
    false,
    useSignedInAccount(),
  );

  // The parent's model leads even when this deployment has stopped offering it, so the control
  // never shows another model than the turn would run.
  const modelPickerProps = turnModelPicker(
    config,
    job.runtime,
    choice,
    setChosenModel,
    t,
    inheritedChoice,
  );
  // A selected source can disappear while Settings is open. Refuse every submit path, and never
  // substitute a same-name model.
  const choiceUnavailable = isModelUnavailable(config, job.runtime, choice, refreshing);

  const offer = useMemo(
    () => effortOffer(config, job.runtime, choice.model, choice.connectionId),
    [config, job.runtime, choice.model, choice.connectionId],
  );
  // A level the model does not offer is shown and sent as Auto (`"auto"`, since the parent's would
  // otherwise be inherited) and named in `effortDropped`. Only once the config has arrived, so the
  // inherited level is not wiped before.
  const wantedEffort = chosenEffort ?? inherited.reasoningEffort ?? '';
  const fits = !config || effortFits(offer, wantedEffort);
  const effort = fits ? wantedEffort : '';

  return {
    config,
    inherited,
    inheritedLabel: choiceLabel(config, choice, t, { unavailable: choiceUnavailable }),
    // Holds Send while the turn would inherit a source that can no longer run.
    inheritedUnavailable: choiceUnavailable,
    choice,
    setChosenModel,
    rewrite: rewriteSource(config, choice),
    effort,
    effortDropped: fits ? '' : wantedEffort,
    setChosenEffort,
    modelPicker: modelPickerProps,
    effortOffer: offer,
  };
}
