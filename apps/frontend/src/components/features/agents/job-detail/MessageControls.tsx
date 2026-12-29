import { useT } from '@/components/providers';
import type { Translator } from '@/lib/i18n/translate';
import { useApplePlatform } from '@/lib/keyboardShortcutPreferences';
import { chordLabel } from '@/lib/keyboardShortcuts';
import { ComposerMessageActions } from '../composer/ConversationComposer';
import { ComposerPlusMenu, type PlusMenuProps } from '../composer/ComposerPlusMenu';
import { PlusSheetButton } from '../composer/DeferredPlusSheet';
import { EffortPicker } from '../composer/EffortPicker';
import { PhoneMessageActions } from '../composer/PhoneMessageActions';
import { Picker } from '../composer/Picker';
import type { MessageOptions } from '../composer/PlusSheet';
import { sameChoice, turnChoice } from '../composer/modelSource';
import { AUTO_EFFORT, effortLabel } from '@/components/features/agents/models/effort';
import type { ContextChip } from '../composer/ContextBar';
import type { useJobComposerSettings } from './useJobComposerSettings';

type Settings = ReturnType<typeof useJobComposerSettings>;

/**
 * The start of the row: the + menu, or the + sheet of a phone, whose message box leaves the model,
 * the reasoning and the prompt options to it.
 */
export function MessageStart({
  phone,
  settings,
  modelRef,
  onOpenOptions,
  goalSummary,
  ...menu
}: PlusMenuProps &
  Pick<MessageOptions, 'modelRef' | 'onOpenOptions'> & {
    phone: boolean;
    settings: Settings;
    onOpen: () => void;
    disabled: boolean;
  }) {
  const { modelPicker, choice, effort, effortOffer, effortDropped, setChosenEffort } = settings;
  if (!phone) return <ComposerPlusMenu goalSummary={goalSummary} {...menu} />;
  const reasoning = effortOffer && {
    value: effort,
    offer: effortOffer,
    connectionId: choice.connectionId,
    dropped: effortDropped,
    onChange: setChosenEffort,
  };
  return (
    <PlusSheetButton
      {...menu}
      model={modelPicker}
      reasoning={modelPicker && reasoning}
      onOpenOptions={onOpenOptions}
      modelRef={modelRef}
    />
  );
}

/** On a phone, a model or a level other than the last turn's: over the text, and can be let go. */
export function changedModelChips(
  { modelPicker, inherited, choice, effort, effortDropped, ...settings }: Settings,
  t: Translator,
): ContextChip[] {
  const chips: ContextChip[] = [];
  if (modelPicker && !sameChoice(turnChoice(inherited), choice))
    chips.push({
      key: 'model',
      kind: t('composer.model'),
      value: modelPicker.optionLabels[modelPicker.value] ?? modelPicker.value,
      onRemove: () => settings.setChosenModel(null),
    });
  if (modelPicker && effort !== (inherited.reasoningEffort ?? ''))
    chips.push({
      key: 'effort',
      kind: t('composer.reasoning'),
      value: effortLabel(effort || AUTO_EFFORT, t),
      // A level the chosen model lacks comes back only with another model.
      onRemove: effortDropped ? undefined : () => settings.setChosenEffort(null),
    });
  return chips;
}

/**
 * The next message's model and reasoning. A model change restarts this member's CLI, which resumes
 * the conversation in the same workspace.
 */
function ModelControls({
  settings,
  modelRef,
}: {
  settings: Settings;
  modelRef: (element: HTMLButtonElement | null) => void;
}) {
  const t = useT();
  const { modelPicker, choice, effort, effortOffer, effortDropped, setChosenEffort } = settings;
  if (!modelPicker) return null;
  return (
    <>
      <span className="flex min-w-0">
        <Picker compact label={t('composer.modelForTurn')} {...modelPicker} triggerRef={modelRef} />
      </span>
      <span className="flex shrink-0">
        <EffortPicker
          label={t('composer.reasoningForTurn')}
          value={effort}
          offer={effortOffer}
          connectionId={choice.connectionId}
          dropped={effortDropped}
          onChange={setChosenEffort}
        />
      </span>
    </>
  );
}

// What the sends say of themselves. On a touch screen Enter breaks the line, so no key is named.

function sendTitle(isActive: boolean, touch: boolean, t: Translator): string {
  if (isActive) return t('composer.queueHint');
  return t(touch ? 'composer.send' : 'composer.sendHint');
}

function steerTitle(touch: boolean, apple: boolean, t: Translator): string {
  const title = t('composer.steerHint');
  return touch ? title : `${title} — ${chordLabel('Enter', apple)}`;
}

/** The end of the row: the model and the sends, or the round button of a phone. */
export function MessageEnd({
  phone,
  touch,
  active,
  drafted,
  blocked,
  busy,
  settings,
  modelRef,
  stop,
  onSteer,
}: {
  phone: boolean;
  touch: boolean;
  /** A run is on, and the message waits for its end. */
  active: boolean;
  drafted: boolean;
  /** Something other than the empty box keeps the message back. */
  blocked: boolean;
  busy: boolean;
  settings: Settings;
  modelRef: (element: HTMLButtonElement | null) => void;
  stop: { live: boolean; stopping: boolean; stop: () => Promise<void> };
  /** Absent for a draft that cannot join the run. */
  onSteer?: () => void;
}) {
  const t = useT();
  const apple = useApplePlatform();
  const label = t(active ? 'composer.queue' : 'composer.send');
  const disabled = blocked || !drafted;
  if (phone)
    return (
      <PhoneMessageActions
        live={stop.live}
        stopping={stop.stopping}
        onStop={() => void stop.stop()}
        {...{ drafted, label, disabled, busy }}
      />
    );
  return (
    <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-1 sm:flex-nowrap">
      <ModelControls settings={settings} modelRef={modelRef} />
      <ComposerMessageActions
        {...{ label, disabled, busy, onSteer }}
        title={sendTitle(active, touch, t)}
        steerLabel={t('composer.steer')}
        labelled={active}
        steerTitle={steerTitle(touch, apple, t)}
      />
    </div>
  );
}
