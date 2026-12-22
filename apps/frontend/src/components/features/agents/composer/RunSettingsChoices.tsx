'use client';

import { useEffect, useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import type { ModelEffortOfferApi } from '@/lib/api/agents';
import { AUTO_EFFORT, effortLabel } from './effort';
import { autoOnlyNote } from './EffortPicker';
import { NewModelsSection } from './NewModelsSection';
import { PickerList } from './PickerList';
import { SegmentedChoice } from './SegmentedChoice';
import type { useComposerModel } from './useComposerModel';
import type { NewModels } from './useNewModels';

/**
 * The run settings panel's models: one list to search, each source's models
 * under its label (`modelMenuSections`), then the new models on offer, if
 * any, under them in the same scrolling area (`NewModelsSection`). A click or Enter chooses and
 * leaves the panel open. Once the last new model is added its section goes,
 * and focus that was on it comes to the list, or its search field.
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
        focusNow={false}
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
 * The reasoning level as segments: Auto, then the levels the model's provider
 * declares for this agent (`EffortPicker` says how they are chosen). Where
 * only Auto is offered, a short note says so, and why on hover. A level the
 * newly chosen model does not offer is named once (`dropped`).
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
  const labels = Object.fromEntries(options.map((level) => [level, effortLabel(level, t)]));
  const note = autoOnlyNote(offer, connectionId, t);
  return (
    <>
      <SegmentedChoice
        name={name}
        label={t('composer.reasoning')}
        value={chosen}
        options={options}
        optionLabels={labels}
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
