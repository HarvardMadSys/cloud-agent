import { useCallback, useMemo, useRef, useState } from 'react';
import { useT } from '@/components/providers';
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
import { sourceMode, type ComposerMode } from './providedModels';

/** The pick a draft kept, with its source; see `NewTaskDraft`. */
interface DraftedPick {
  chosenModel: string;
  chosenModelConnectionId: string;
}

/**
 * The model a new task starts on, as two values, never one: what the owner
 * picked in the composer, which a draft keeps, and what the server resolved
 * for them, which is read again on every visit so a pin saved in Settings
 * meanwhile takes effect. The control shows the pick while it is on offer,
 * else the resolved model. A fallback is therefore never mistaken for a pick
 * and never saved as one.
 *
 * `default_model` is what the server resolved for *this owner*: their pin,
 * else the model their last task used, else the deployment default. It is
 * the only thing allowed to fill the control in. There is deliberately no
 * "first model in the list" fallback. The model decides what runs the task —
 * models differ in cost, speed and what they can do — so picking one on the
 * owner's behalf is the same mistake as picking a repository for them, which
 * the composer already refuses to do. With nothing resolved the control
 * stays empty and Run waits, exactly as it does for an unset repository.
 *
 * Both values carry their source (see `modelSource`). A model on a source
 * that cannot run here — another agent was chosen, or the connection was
 * disabled or no longer lists it — stays on screen marked so and holds Run. It never gives
 * way to the resolved model: that would bill another account.
 *
 * The composer's `mode` runs one kind of source. A value of the other kind is
 * not shown at all, neither marked nor run, and comes back when the owner
 * switches back to its mode. A draft keeps the pick of the mode it was in.
 * The Model menu lists both kinds for the agent, each source under its own
 * heading and the owner's own plan last: choosing a model of the other kind
 * is how the owner switches (`switchMode`).
 */
export function useComposerModel(
  drafted: DraftedPick | null,
  runtime: string,
  mode: ComposerMode,
  switchMode?: (mode: ComposerMode) => void,
) {
  const t = useT();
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
    if (sourceMode(pick.connectionId) !== mode) switchMode?.(sourceMode(pick.connectionId));
  };
  const [resolved, setResolved] = useState<ModelChoice>(NO_MODEL);
  const trigger = useRef<HTMLButtonElement | null>(null);
  // The config's model list is the create endpoint's own predicate;
  // /v1/models answers for the browsing user and offered models whose first
  // agent call then 404ed.
  const adoptModels = useCallback((loaded: AgentConfigApi) => {
    setConfig(loaded);
    // A source already displayed on this visit must not change silently when
    // its connection disappears and the server resolves another default.
    setResolved((current) => (current.connectionId ? current : resolvedChoice(loaded)));
  }, []);
  const listed = useMemo(() => listedChoices(config, runtime, mode), [config, runtime, mode]);
  // What the menu lists: this mode's sources, and the other mode's where the
  // owner can switch to it.
  const switchable = Boolean(switchMode);
  const offered = useMemo(
    () => (switchable ? listedChoices(config, runtime) : listed),
    [config, runtime, listed, switchable],
  );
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
  // Named apart from the repository, so Run's title says which control to
  // look at, and a Run without one points at the empty control.
  const missingModel = !choice.model && (offered.length > 0 || unavailable !== null);
  const picker = modelPicker(config, offered, unavailable ?? choice, choose, t, {
    runtime,
    grouped: switchable,
  });
  // Said beside the composer while a pick that cannot run holds Run.
  let unavailableHint = '';
  if (unavailable) {
    const label = picker.optionLabels[picker.value];
    unavailableHint = t('modelSource.unavailableHint', { label, runtime });
  }
  const modelControl = useMemo(
    () => ({
      attach: (element: HTMLButtonElement | null) => {
        trigger.current = element;
      },
      pointIfMissing: () => {
        if (missingModel) trigger.current?.focus();
      },
      /** For a control that goes away once used, such as the plan's way back. */
      focus: () => trigger.current?.focus(),
    }),
    [missingModel],
  );
  // What a draft keeps: the pick and its source, never the model shown.
  const draftFields = useMemo(
    () => ({ chosenModel: chosen.model, chosenModelConnectionId: chosen.connectionId ?? '' }),
    [chosen],
  );
  return {
    choice,
    draftFields,
    // What a create request names: the model, and its connection when it has one.
    requestFields: {
      model: choice.model,
      ...(choice.connectionId ? { model_connection_id: choice.connectionId } : {}),
    },
    unavailableHint,
    // What the prompt rewriter calls: the model shown, on its own connection.
    rewrite: rewriteSource(config, choice),
    adoptModels,
    missingModel,
    picker,
    modelControl,
  };
}
