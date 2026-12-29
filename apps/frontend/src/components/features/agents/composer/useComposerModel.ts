import { useCallback, useMemo, useState } from 'react';
import { useLocale } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import {
  listedChoices,
  modelPicker,
  NO_MODEL,
  rewriteSource,
  sameChoice,
  storedChoice,
  type ModelChoice,
} from './modelSource';
import type { SubscriptionPlanState } from './planSignIn';
import { sourceMode, type ComposerMode } from '@/components/features/agents/models/providedModels';
import type { PreTaskSignInTarget } from '../workspace/PreTaskSignInDialog';
import type { useStartModel } from './useStartModel';

/** Use the same rules for the account menu's preview and the model sent with a task. */
function selectionFor(
  mode: ComposerMode,
  listed: ModelChoice[],
  chosen: ModelChoice | undefined,
  start: ModelChoice,
) {
  for (const candidate of [chosen, start]) {
    if (!candidate?.model || sourceMode(candidate.connectionId) !== mode) continue;
    if (listed.some((option) => sameChoice(option, candidate))) {
      return { choice: candidate, unavailable: null };
    }
    // A pick with no connection gives way. A missing source must never silently bill another.
    if (candidate.connectionId) return { choice: NO_MODEL, unavailable: candidate };
  }
  return { choice: NO_MODEL, unavailable: null };
}

/** The pick a draft kept, with its source; see `NewTaskDraft`. */
interface DraftedPick {
  chosenModel: string;
  chosenModelConnectionId: string;
}

/**
 * The model a new task starts on: what the owner picked, which a draft keeps, else what the server
 * resolved for them (`useStartModel`), which is read again on every visit and never saved as a
 * pick. There is deliberately no "first model in the list" fallback: with nothing resolved the
 * control stays empty and Run waits. A model on a source that cannot run here stays on screen
 * marked so and holds Run; giving way to the resolved model would bill another account. A value of
 * the other mode's kind is not shown, and comes back with its mode; choosing a model of the other
 * kind switches the mode, and choosing any keeps the agent it was chosen for.
 */
export function useComposerModel(
  drafted: DraftedPick | null,
  runtime: string,
  mode: ComposerMode,
  switchMode: (mode: ComposerMode) => void,
  { start, adoptStart }: ReturnType<typeof useStartModel>,
  onPlanSignIn?: (target: PreTaskSignInTarget) => void,
  subscriptions?: SubscriptionPlanState,
) {
  const { locale, t } = useLocale();
  const [config, setConfig] = useState<AgentConfigApi | null>(null);
  // One pick per mode, each kept while the owner is in the other.
  const [picks, setPicks] = useState<Partial<Record<ComposerMode, ModelChoice>>>(() => {
    const kept = drafted
      ? storedChoice(drafted.chosenModel, drafted.chosenModelConnectionId)
      : NO_MODEL;
    return kept.model ? { [sourceMode(kept.connectionId)]: kept } : {};
  });
  const chosen = picks[mode] ?? NO_MODEL;
  const keep = useCallback(
    (pick: ModelChoice) =>
      setPicks((current) => ({ ...current, [sourceMode(pick.connectionId)]: pick })),
    [],
  );
  const choose = (pick: ModelChoice) => {
    keep(pick);
    switchMode(sourceMode(pick.connectionId));
  };
  const adoptModels = useCallback(
    (loaded: AgentConfigApi, provisional = false) => {
      setConfig(loaded);
      adoptStart(loaded, provisional);
    },
    [adoptStart],
  );
  const listed = useMemo(() => listedChoices(config, runtime, mode), [config, runtime, mode]);
  // The menu lists the other mode's sources too, which the owner can switch to.
  const offered = useMemo(() => listedChoices(config, runtime), [config, runtime]);
  const { choice, unavailable } = selectionFor(mode, listed, chosen, start.choice);
  const missingModel = !choice.model && (offered.length > 0 || unavailable !== null);
  const picker = modelPicker(config, offered, unavailable ?? choice, choose, t, {
    grouped: true,
    keptSignIns: subscriptions?.kept ?? null,
    quotaNotice: (runtime) =>
      subscriptions?.formatNotice?.(subscriptions.snapshots.get(runtime), t, locale),
    onPlanSignIn,
  });
  // Said beside the composer while a pick that cannot run holds Run.
  let unavailableHint = '';
  if (unavailable) {
    const label = picker.optionLabels[picker.value];
    unavailableHint = t('modelSource.unavailableHint', { label, runtime });
  }
  // The pick and its source, never the model shown.
  const draftFields = useMemo(
    () => ({ chosenModel: chosen.model, chosenModelConnectionId: chosen.connectionId ?? '' }),
    [chosen],
  );
  return {
    choice,
    /** Preview the exact destination before a source switch. Never pick an arbitrary model. */
    destination: (next: ComposerMode, agent: string) => {
      const { choice } = selectionFor(
        next,
        listedChoices(config, agent, next),
        picks[next],
        start.choice,
      );
      return choice.model ? choice : null;
    },
    draftFields,
    requestFields: {
      model: choice.model,
      ...(choice.connectionId ? { model_connection_id: choice.connectionId } : {}),
    },
    unavailableHint,
    rewrite: rewriteSource(config, choice),
    adoptModels,
    missingModel,
    picker,
  };
}
