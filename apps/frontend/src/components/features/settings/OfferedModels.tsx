'use client';

import { useState } from 'react';
import { useT } from '@/components/providers';
import {
  CHECK_LIMIT,
  CONNECTION_FULL,
  takenModel,
  VERIFICATION_FAILED,
  VERIFICATION_TIMEOUT,
  type KeptModelOffer,
  type ModelConnection,
} from '@/lib/api/modelConnections';
import type { TranslationKey } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';

export interface AddFailure {
  key: TranslationKey;
  values?: Record<string, string>;
}

/** What a refused add says. Nothing was added, whatever the reason. */
export function addFailure(cause: unknown, model: string): AddFailure {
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
  return { key: 'connections.kept.failed', values: { model } };
}

/**
 * The models one connection could add from what its provider keeps for this
 * service, each with a button that adds it. Adding verifies that one model
 * with the connection's saved key, which uses one hourly check and can take a
 * minute; nothing is added without the click. `add` answers the connection as
 * saved, or nothing when the answer was overtaken by another change.
 */
export function OfferedModels({
  offer,
  add,
  onAdded,
  disabled = false,
  heading,
}: {
  offer: KeptModelOffer;
  add: (model: string) => Promise<ModelConnection | undefined>;
  onAdded?: (connection: ModelConnection | undefined, model: string) => void;
  disabled?: boolean;
  /**
   * The group's title. Left out, it says the models are also available on
   * the connection, as under a connection's own models in Settings → Models.
   * `null` shows none, for a notice whose own title says what these are; the
   * connection's name still names the group for assistive technology.
   */
  heading?: string | null;
}) {
  const t = useT();
  const [adding, setAdding] = useState<string | null>(null);
  // Models added here that `offer` still lists: it has not been read again
  // since, so its room does not count them yet. A fresh offer that no longer
  // lists one counts it in its room, so it is forgotten rather than counted
  // twice, and offered again should it later leave the connection.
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
      setFailure(addFailure(cause, model));
    } finally {
      setAdding(null);
    }
  }

  const title =
    heading === undefined ? t('connections.kept.title', { name: offer.connection_name }) : heading;
  return (
    <div
      role="group"
      aria-label={title ?? offer.connection_name}
      className="mt-3 min-w-0 space-y-2"
    >
      {title ? <p className="text-sm font-medium">{title}</p> : null}
      <p className="text-xs leading-5 text-muted">
        {t(full ? 'connections.kept.full' : 'connections.kept.hint')}
      </p>
      <ul className="flex flex-wrap gap-2">
        {models.map((model) => (
          <li key={model} className="min-w-0">
            <button
              type="button"
              className="ui-button ui-button-secondary min-h-11 max-w-full whitespace-normal break-all"
              disabled={disabled || full || adding !== null}
              onClick={() => void addOne(model)}
            >
              {t(adding === model ? 'connections.kept.adding' : 'connections.kept.add', { model })}
            </button>
          </li>
        ))}
      </ul>
      {adding ? (
        <p role="status" className="text-xs text-muted">
          {t('connections.kept.verifying', { model: adding })}
        </p>
      ) : null}
      {failure ? (
        <p role="alert" className="text-sm text-status-error">
          {t(failure.key, failure.values)}
        </p>
      ) : null}
    </div>
  );
}
