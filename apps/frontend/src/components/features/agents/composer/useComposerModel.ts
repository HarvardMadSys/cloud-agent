import { useCallback, useMemo, useState } from 'react';
import { useLocale } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import {
  listedChoices,
  modelPicker,
  NO_MODEL,
  resolvedChoice,
  rewriteSource,
  sameChoice,
  storedChoice,
  type ModelChoice,
} from './modelSource';
import { useSubscriptionPlanState } from './planSignIn';
import { sourceMode, type ComposerMode } from './providedModels';
import type { PreTaskSignInTarget } from '../workspace/PreTaskSignInDialog';

/** The pick a draft kept, with its source; see `NewTaskDraft`. */
interface DraftedPick {
  chosenModel: string;
  chosenModelConnectionId: string;
}

/**
 * The model a new task starts on: what the owner picked, which a draft keeps, else what the server
 * resolved for them, which is read again on every visit and never saved as a pick. There is
 * deliberately no "first model in the list" fallback: with nothing resolved the control stays empty
 * and Run waits. A model on a source that cannot run here stays on screen marked so and holds Run;
 * giving way to the resolved model would bill another account. A value of the other mode's kind is
 * not shown, and comes back with its mode; choosing a model of the other kind switches the mode.
 */
export function useComposerModel(
  drafted: DraftedPick | null,
  runtime: string,
  mode: ComposerMode,
  switchMode: (mode: ComposerMode) => void,
  onPlanSignIn?: (target: PreTaskSignInTarget) => void,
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
    const next = sourceMode(pick.connectionId);
    if (next !== mode) switchMode(next);
  };
  const [{ resolved }, setResolved] = useState({ resolved: NO_MODEL, provisional: false });
  const adoptModels = useCallback((loaded: AgentConfigApi, provisional = false) => {
    setConfig(loaded);
    // A source already displayed on this visit must not change silently when its connection
    // disappears and the server resolves another default. One from a `provisional` config, the last
    // visit's, gives way to what the server resolves now; Run waits for that.
    setResolved((current) =>
      current.resolved.connectionId && !current.provisional
        ? current
        : { resolved: resolvedChoice(loaded), provisional },
    );
  }, []);
  const listed = useMemo(() => listedChoices(config, runtime, mode), [config, runtime, mode]);
  // The menu lists the other mode's sources too, which the owner can switch to.
  const offered = useMemo(() => listedChoices(config, runtime), [config, runtime]);
  let choice = NO_MODEL;
  let unavailable: ModelChoice | null = null;
  for (const candidate of [chosen, resolved]) {
    if (!candidate.model || sourceMode(candidate.connectionId) !== mode) continue;
    if (listed.some((option) => sameChoice(option, candidate))) {
      choice = candidate;
      break;
    }
    // A pick with no connection cannot run, and gives way.
    if (candidate.connectionId) {
      unavailable = candidate;
      break;
    }
  }
  const missingModel = !choice.model && (offered.length > 0 || unavailable !== null);
  const { kept: keptSignIns, snapshots: subscriptionSnapshots } = useSubscriptionPlanState(config);
  const picker = modelPicker(config, offered, unavailable ?? choice, choose, t, {
    grouped: true,
    keptSignIns,
    subscriptionSnapshots,
    locale,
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
