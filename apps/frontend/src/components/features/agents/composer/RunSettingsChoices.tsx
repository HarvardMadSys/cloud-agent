'use client';

import { useEffect, useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import type { ModelEffortOfferApi } from '@/lib/api/agents';
import { AUTO_EFFORT, effortLabel } from '@/components/features/agents/models/effort';
import { autoOnlyNote } from './EffortPicker';
import { NewModelsSection } from './NewModelsSection';
import { PickerList } from './PickerList';
import type { useComposerModel } from './useComposerModel';
import type { NewModels } from './useNewModels';

/**
 * The run settings panel's models, then the new models on offer in the same scrolling area. Once
 * the last new model is added, focus that was on its section comes to the list or its search field.
 */
export function ModelChoices({
  agent,
  picker,
  newModels,
}: {
  /** The agent these models are for. */
  agent: string;
  picker: ReturnType<typeof useComposerModel>['picker'];
  newModels: Pick<NewModels, 'offers' | 'onAdded' | 'markSeen'>;
}) {
  const t = useT();
  const id = useId();
  const wrapper = useRef<HTMLDivElement>(null);
  const [refocus, setRefocus] = useState(false);
  const { value, options, optionLabels, onChange, ...sections } = picker;

  useEffect(() => {
    if (!refocus) return;
    setRefocus(false);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    wrapper.current
      ?.querySelector<HTMLElement>('[role="combobox"], [role="listbox"][tabindex="0"]')
      ?.focus();
  }, [refocus]);

  return (
    <div ref={wrapper} className="flex min-h-0 flex-1 flex-col">
      <PickerList
        id={id}
        of={agent}
        label={t('composer.model')}
        value={value}
        options={options}
        optionLabels={optionLabels}
        {...sections}
        onChoose={onChange}
      >
        {options.length ? null : (
          <p className="px-2.5 py-2 text-[13px] text-secondary">{t('composer.noModels')}</p>
        )}
        <NewModelsSection
          offers={newModels.offers}
          onSeen={newModels.markSeen}
          onAdded={(connection, model) => {
            newModels.onAdded(connection, model);
            setRefocus(true);
          }}
        />
      </PickerList>
    </div>
  );
}

/**
 * The reasoning level as segments, with a note where only Auto is offered. `dropped` names a level
 * the newly chosen model does not offer.
 */
export function ReasoningChoice({
  name,
  value,
  offer,
  connectionId,
  dropped,
  onChange,
}: {
  name: string;
  /** `''` is Auto. */
  value: string;
  offer: ModelEffortOfferApi;
  connectionId: string | null;
  dropped: string;
  onChange: (next: string) => void;
}) {
  const t = useT();
  const options = [AUTO_EFFORT, ...(offer.status === 'supported' ? offer.levels : [])];
  const chosen = value || AUTO_EFFORT;
  const note = autoOnlyNote(offer, connectionId, t);
  return (
    <>
      <SegmentedControl
        kind="radio"
        name={name}
        label={t('composer.reasoning')}
        size="sm"
        layout="wrap"
        value={chosen}
        items={options.map((level) => ({ value: level, label: effortLabel(level, t) }))}
        onChange={(next) => onChange(next === AUTO_EFFORT ? '' : next)}
      />
      {note ? (
        <p title={note} className="px-1.5 text-xs text-secondary">
          <span>{t('effort.autoOnly')}</span>
          <span className="sr-only"> {note}</span>
        </p>
      ) : null}
      {dropped ? (
        <p role="status" className="px-1.5 text-xs text-status-warning">
          {t('effort.dropped', { level: effortLabel(dropped, t) })}
        </p>
      ) : null}
    </>
  );
}
