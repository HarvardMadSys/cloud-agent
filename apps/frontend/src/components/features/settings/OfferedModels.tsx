'use client';

import { Badge } from '@/components/ui/Badge';
import { ErrorText } from '@/components/ui/ErrorText';
import { useState } from 'react';
import { useT } from '@/components/providers';
import {
  CHECK_LIMIT,
  CONNECTION_CHANGED,
  CONNECTION_FULL,
  takenModel,
  VERIFICATION_FAILED,
  VERIFICATION_TIMEOUT,
  type KeptModelOffer,
  type ModelConnection,
} from '@/lib/api/modelConnections';
import type { TranslationKey } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { SettingsGroup, SettingsRow } from './layout';

export interface AddFailure {
  key: TranslationKey;
  values?: Record<string, string>;
}

/** What a refused add says. Nothing was added, whatever the reason. */
function addFailure(cause: unknown, model: string): AddFailure {
  const taken = takenModel(cause);
  if (taken) {
    return {
      key: 'connections.modelTaken',
      values: { model: taken.model, name: taken.connection },
    };
  }
  const code = cause instanceof APIError ? cause.code : undefined;
  if (code === VERIFICATION_FAILED) return { key: 'connections.kept.unusable', values: { model } };
  if (code === CHECK_LIMIT) return { key: 'connections.kept.limited' };
  if (code === VERIFICATION_TIMEOUT) return { key: 'connections.timedOut' };
  if (code === CONNECTION_FULL) return { key: 'connections.kept.full' };
  if (code === CONNECTION_CHANGED) return { key: 'connections.changedSince' };
  return { key: 'connections.kept.failed', values: { model } };
}

/**
 * The models whose Add takes focus once `model`'s is gone, nearest first, those after it before
 * those before it.
 */
export function nearby(models: readonly string[], model: string): string[] {
  const at = models.indexOf(model);
  return [...models.slice(at + 1), ...models.slice(0, Math.max(at, 0)).reverse()];
}

interface RowProps {
  model: string;
  isNew: boolean;
  /** The model being added, if any. */
  adding: string | null;
  disabled: boolean;
  focus?: string;
  compact: boolean;
  onAdd: () => void;
}

function OfferedRow({ model, isNew, adding, disabled, focus, compact, onAdd }: RowProps) {
  const t = useT();
  const busy = adding === model;
  const button = (
    <button
      type="button"
      data-focus={focus}
      aria-label={t(busy ? 'connections.kept.adding' : 'connections.kept.add', { model })}
      className={`ui-button ui-button-secondary shrink-0 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:min-h-11 ${compact ? 'ml-auto min-h-6 py-0' : 'min-h-8'}`}
      disabled={disabled}
      // aria-disabled while one is added, so the button just pressed keeps focus.
      aria-disabled={adding !== null}
      onClick={onAdd}
    >
      {t(busy ? 'connections.kept.addingShort' : 'connections.kept.addShort')}
    </button>
  );
  if (!compact) {
    return (
      <SettingsRow as="li" mono title={model} badge={isNew ? t('connections.kept.new') : undefined}>
        {button}
      </SettingsRow>
    );
  }
  return (
    <li className="flex min-w-0 items-center gap-2 py-0.5">
      <span className="min-w-0 break-all font-mono text-[13px]">{model}</span>
      {isNew ? <Badge tone="accent">{t('connections.kept.new')}</Badge> : null}
      {button}
    </li>
  );
}

/** Why no model can be added to a connection that has all it can list. */
function FullNote({ compact }: { compact: boolean }) {
  const t = useT();
  return (
    <p
      className={`leading-5 text-secondary ${compact ? 'text-xs' : 'mt-0.5 max-w-xl text-pretty text-[13px]'}`}
    >
      {t('connections.kept.full')}
    </p>
  );
}

/**
 * The models one connection could add from what its provider keeps for this service. Adding
 * verifies that model with the connection's saved key, which uses one hourly check. `add` answers
 * the saved connection, or nothing when another change overtook it.
 */
export function OfferedModels({
  offer,
  add,
  onAdded,
  onFailure,
  disabled = false,
  heading,
  isNew,
  className = 'mt-3',
  focusName,
  compact = false,
}: {
  offer: KeptModelOffer;
  add: (model: string) => Promise<ModelConnection | undefined>;
  onAdded?: (connection: ModelConnection | undefined, model: string) => void;
  /** Says why a model was not added, in place of the line here: the offer may be gone by then. */
  onFailure?: (failure: AddFailure, cause: unknown) => void;
  disabled?: boolean;
  /**
   * The group's title; left out, it says the models are also available on the connection. `null`
   * shows none.
   */
  heading?: string | null;
  isNew?: (model: string) => boolean;
  className?: string;
  /** Names each model's Add (`data-focus`), for focus to return to. */
  focusName?: (model: string) => string;
  /** Tighter rows, for a small panel such as the composer's run settings. */
  compact?: boolean;
}) {
  const t = useT();
  const [adding, setAdding] = useState<string | null>(null);
  // Models added here that `offer`, not read again since, still lists and does not count in its
  // room. One a fresh offer no longer lists is forgotten.
  const [added, setAdded] = useState<string[]>([]);
  const [failure, setFailure] = useState<AddFailure | null>(null);
  const pending = added.filter((model) => offer.models.includes(model));
  if (pending.length !== added.length) setAdded(pending);
  const models = offer.models.filter((model) => !pending.includes(model));
  if (models.length === 0) return null;
  const full = offer.room - pending.length <= 0;

  async function addOne(model: string) {
    if (adding) return;
    setAdding(model);
    setFailure(null);
    try {
      const connection = await add(model);
      setAdded((current) => [...current, model]);
      onAdded?.(connection, model);
    } catch (cause) {
      const why = addFailure(cause, model);
      if (onFailure) onFailure(why, cause);
      else setFailure(why);
    } finally {
      setAdding(null);
    }
  }

  const title =
    heading === undefined ? t('connections.kept.title', { name: offer.connection_name }) : heading;
  const note = full ? <FullNote compact={compact} /> : null;
  const rows = models.map((model) => (
    <OfferedRow
      key={model}
      model={model}
      isNew={Boolean(isNew?.(model))}
      adding={adding}
      disabled={disabled || full}
      focus={focusName?.(model)}
      compact={compact}
      onAdd={() => void addOne(model)}
    />
  ));
  return (
    <div
      role="group"
      aria-label={title ?? offer.connection_name}
      data-offered-models={models.some((model) => isNew?.(model)) ? 'new' : ''}
      className={`${className} min-w-0 ${compact ? 'space-y-2' : ''}`}
    >
      {title ? (
        <p
          className={
            compact ? 'text-sm font-medium' : 'text-[13px] font-medium leading-5 text-secondary'
          }
        >
          {title}
        </p>
      ) : null}
      {compact ? (
        <>
          <ul className="divide-y divide-border">{rows}</ul>
          {note}
        </>
      ) : (
        <>
          {note}
          <SettingsGroup as="ul" rows={models}>
            {rows}
          </SettingsGroup>
        </>
      )}
      {adding ? (
        <p
          role="status"
          className={`text-muted ${compact ? 'text-xs' : 'mt-3 text-[13px] leading-5'}`}
        >
          {t('connections.kept.verifying', { model: adding })}
        </p>
      ) : null}
      {failure ? (
        <ErrorText role="alert" className={compact ? 'text-sm' : 'mt-3 text-[13px] leading-5'}>
          {t(failure.key, failure.values)}
        </ErrorText>
      ) : null}
    </div>
  );
}
