'use client';

import { CrossfadeLabel } from '@/components/ui/CrossfadeLabel';
import { CheckIcon, CloseIcon } from '@/components/ui/icons';
import { Spinner } from '@/components/ui/Spinner';
import { useState, type KeyboardEvent, type ReactNode } from 'react';
import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import {
  connectionReason,
  connectionAgentNames,
} from '@/components/features/agents/models/modelConnectionDisplay';
import type { ModelChecks, ModelCheckState } from '@/lib/api/modelConnectionEdits';
import type { ModelStatus } from '@/lib/api/modelConnections';
import { isModelId, withModel } from './modelConnectionChanges';
import { ModelSuggestions } from './ModelSuggestions';
import type { Suggestions } from './useModelSuggestions';
import { IconButton } from '@/components/ui/IconButton';
import { isComposingText } from '@/lib/keyboardShortcuts';

const inputClass = 'ui-input w-full min-w-0 font-mono';

const CHECK_KEYS = {
  waiting: 'connections.check.waiting',
  checking: 'connections.check.checking',
  checked: 'connections.check.checked',
} as const satisfies Record<ModelCheckState, string>;

const CHECK_MARKS: Record<ModelCheckState, ReactNode> = {
  waiting: <span className="h-1.5 w-1.5 rounded-full bg-border-strong" />,
  checking: <Spinner />,
  checked: <CheckIcon size={12} />,
};

/**
 * How far the save is with a model. It keeps the width of the longest state, so the chips after it
 * stay where they are.
 */
function CheckState({ state }: { state: ModelCheckState }) {
  const t = useT();
  return (
    <span className="flex items-center gap-1 text-[12px] text-secondary">
      <span aria-hidden="true" className="grid h-3 w-3 shrink-0 place-items-center">
        {CHECK_MARKS[state]}
      </span>
      <span className="inline-grid [&>*]:col-start-1 [&>*]:row-start-1">
        {Object.values(CHECK_KEYS).map((key) => (
          <span
            key={key}
            aria-hidden="true"
            data-words={t(key)}
            className="invisible before:content-[attr(data-words)]"
          />
        ))}
        <CrossfadeLabel id={state}>{t(CHECK_KEYS[state])}</CrossfadeLabel>
      </span>
    </span>
  );
}

/**
 * One model ID as a chip, with how far a save in flight is with it, or the result of the last
 * refused save.
 */
function ModelChip({
  model,
  result,
  check,
  disabled,
  onRemove,
}: {
  model: string;
  result: ModelStatus | undefined;
  check: ModelCheckState | undefined;
  disabled: boolean;
  onRemove: () => void;
}) {
  const t = useT();
  const refused = result !== undefined && result.runtimes.length === 0;
  return (
    <li className="flex max-w-full min-w-0 items-center gap-1 rounded-md bg-surface-hover py-1 pl-2">
      <span className="min-w-0">
        <span className="block break-all font-mono text-[12px] text-foreground">{model}</span>
        {check ? <CheckState state={check} /> : null}
        {result ? (
          <span
            className={`block text-[12px] ${refused ? 'text-status-warning' : 'text-status-success'}`}
          >
            {refused
              ? t('connections.modelRefused', { reason: connectionReason(result.category, t) })
              : t('connections.agents', { agents: connectionAgentNames(result.runtimes) })}
          </span>
        ) : null}
      </span>
      <IconButton
        disabled={disabled}
        label={t('connections.removeModel', { model })}
        onClick={onRemove}
        className="-my-0.5"
      >
        <CloseIcon size={14} />
      </IconButton>
    </li>
  );
}

/** Model ID suggestions from the provider's list, and how to ask for them. */
interface ModelSuggest {
  suggestions: Suggestions | null;
  /** What the form still needs before it can ask; `null` when it can. */
  missing: 'details' | 'url' | 'newKey' | null;
  onLoad: () => void;
}

/**
 * Model IDs: Enter or **Add** keeps a typed ID as a chip. One still in the line when the form is
 * saved counts too.
 */
export function ModelIdsField({
  models,
  draft,
  max,
  results,
  checks = {},
  invalid,
  disabled,
  suggest,
  onModels,
  onDraft,
}: {
  models: string[];
  draft: string;
  max: number;
  /** Each model's result from the last refused save, by model ID. */
  results: Record<string, ModelStatus>;
  /** How far a save in flight is with each model it verifies, by model ID. */
  checks?: ModelChecks;
  /** A model ID the form or the server found malformed. */
  invalid: boolean;
  disabled: boolean;
  suggest: ModelSuggest;
  onModels: (models: string[]) => void;
  onDraft: (draft: string) => void;
}) {
  const t = useT();
  const full = models.length >= max;
  const [malformed, setMalformed] = useState(false);
  const problem = malformed || invalid;

  function add() {
    if (!draft.trim() || full) return;
    if (!isModelId(draft)) {
      setMalformed(true);
      return;
    }
    onModels(withModel(models, draft));
    onDraft('');
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Enter' && !isComposingText(event.nativeEvent)) {
      // Enter keeps the ID; the form is saved with its own button.
      event.preventDefault();
      add();
    }
  }

  return (
    <div>
      <FormField
        label={t('connections.models')}
        about={
          <>
            <p>{t('connections.modelsHint', { max })}</p>
            <p>{t('connections.billing')}</p>
          </>
        }
        error={problem ? t('connections.invalid.model') : undefined}
      >
        {(control) => (
          <>
            {models.length ? (
              <ul aria-label={t('connections.modelList')} className="flex flex-wrap gap-1.5">
                {models.map((model) => (
                  <ModelChip
                    key={model}
                    model={model}
                    result={results[model]}
                    check={checks[model]}
                    disabled={disabled}
                    onRemove={() => onModels(models.filter((item) => item !== model))}
                  />
                ))}
              </ul>
            ) : null}
            <div className="flex gap-2">
              <input
                {...control}
                className={inputClass}
                value={draft}
                onChange={(event) => {
                  setMalformed(false);
                  onDraft(event.target.value);
                }}
                onKeyDown={onKeyDown}
                disabled={disabled || full}
                maxLength={200}
                placeholder={models.length ? t('connections.anotherModel') : 'gpt-4.1'}
                spellCheck={false}
                autoComplete="off"
              />
              <Button
                onClick={add}
                disabled={disabled || full || !draft.trim()}
                className="shrink-0"
              >
                {t('connections.addModel')}
              </Button>
            </div>
          </>
        )}
      </FormField>
      <ModelSuggestions
        {...suggest}
        models={models}
        draft={draft}
        max={max}
        disabled={disabled}
        onPick={(model) => {
          if (full) return;
          setMalformed(false);
          onModels(withModel(models, model));
          // The line was narrowing the list; picking is what it was typed for.
          onDraft('');
        }}
      />
    </div>
  );
}
