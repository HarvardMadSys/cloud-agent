'use client';

import { ErrorText } from '@/components/ui/ErrorText';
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
import { SettingsGroup, SettingsRow } from './layout';

interface AddFailure {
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
  return { key: 'connections.kept.failed', values: { model } };
}

/**
 * Once `model` is added its Add goes: the models whose Add takes focus
 * instead, nearest first, those after it before those before it. Some may
 * have gone too, added since and not yet read again.
 */
export function nearby(models: readonly string[], model: string): string[] {
  const at = models.indexOf(model);
  return [...models.slice(at + 1), ...models.slice(0, Math.max(at, 0)).reverse()];
}

/** One offered model in a small panel: its id, New where it is one, and the button that adds it. */
function CompactRow({
  model,
  fresh,
  adding,
  disabled,
  focus,
  onAdd,
}: {
  model: string;
  fresh: boolean;
  /** The model being added, if any. */
  adding: string | null;
  disabled: boolean;
  focus?: string;
  onAdd: () => void;
}) {
  const t = useT();
  const busy = adding === model;
  return (
    <li className="flex min-w-0 items-center gap-2 py-0.5">
      <span className="min-w-0 break-all font-mono text-[13px]">{model}</span>
      {fresh ? (
        <span className="shrink-0 rounded-full bg-accent-subtle px-2 py-0.5 text-[12px] font-medium text-accent">
          {t('connections.kept.new')}
        </span>
      ) : null}
      <button
        type="button"
        data-focus={focus}
        // The row shows the model; the button's name says which it adds.
        aria-label={t(busy ? 'connections.kept.adding' : 'connections.kept.add', { model })}
        className="ui-button ui-button-secondary ml-auto min-h-6 shrink-0 py-0 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
        disabled={disabled}
        // Waiting, not disabled, while one is added: a browser takes focus
        // from a disabled button, and one of these was just pressed. A press
        // then adds nothing.
        aria-disabled={adding !== null}
        onClick={onAdd}
      >
        {t(busy ? 'connections.kept.addingShort' : 'connections.kept.addShort')}
      </button>
    </li>
  );
}

/** One offered model on Settings → Models: a row of the group, with Add as its button. */
function SettingsOfferedRow({
  model,
  fresh,
  adding,
  disabled,
  focus,
  onAdd,
}: {
  model: string;
  fresh: boolean;
  adding: string | null;
  disabled: boolean;
  focus?: string;
  onAdd: () => void;
}) {
  const t = useT();
  const busy = adding === model;
  return (
    <SettingsRow as="li" mono title={model} badge={fresh ? t('connections.kept.new') : undefined}>
      <button
        type="button"
        data-focus={focus}
        aria-label={t(busy ? 'connections.kept.adding' : 'connections.kept.add', { model })}
        className="ui-button ui-button-secondary min-h-8 shrink-0 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
        disabled={disabled}
        // Waiting, not disabled, as in the small panel's row.
        aria-disabled={adding !== null}
        onClick={onAdd}
      >
        {t(busy ? 'connections.kept.addingShort' : 'connections.kept.addShort')}
      </button>
    </SettingsRow>
  );
}

interface GroupProps {
  /** The group's name for assistive technology. */
  label: string;
  title: string | null;
  /** `new` where the group holds a new model, for the Models page's landing. */
  marked: string;
  className: string;
  /** What adding costs, or that the connection is full. */
  hint: string;
  status: string | null;
  alert: string | null;
  children: React.ReactNode;
}

/** The offered models on Settings → Models: a label, what adding costs, and one group of rows. */
function SettingsOfferedGroup({
  label,
  title,
  marked,
  className,
  hint,
  status,
  alert,
  children,
}: GroupProps) {
  return (
    <div
      role="group"
      aria-label={label}
      data-offered-models={marked}
      className={`${className} min-w-0`}
    >
      {title ? <p className="text-[13px] font-medium leading-5 text-secondary">{title}</p> : null}
      <p className="mt-0.5 max-w-xl text-pretty text-[13px] leading-5 text-secondary">{hint}</p>
      <SettingsGroup as="ul">{children}</SettingsGroup>
      {status ? (
        <p role="status" className="mt-3 text-[13px] leading-5 text-muted">
          {status}
        </p>
      ) : null}
      {alert ? (
        <ErrorText role="alert" className="mt-3 text-[13px] leading-5">
          {alert}
        </ErrorText>
      ) : null}
    </div>
  );
}

/** The offered models in a small panel: tight rows, with what adding costs after them. */
function CompactGroup({
  label,
  title,
  marked,
  className,
  hint,
  status,
  alert,
  children,
}: GroupProps) {
  return (
    <div
      role="group"
      aria-label={label}
      data-offered-models={marked}
      className={`${className} min-w-0 space-y-2`}
    >
      {title ? <p className="text-sm font-medium">{title}</p> : null}
      <ul className="divide-y divide-border">{children}</ul>
      <p className="text-xs leading-5 text-secondary">{hint}</p>
      {status ? (
        <p role="status" className="text-xs text-muted">
          {status}
        </p>
      ) : null}
      {alert ? (
        <ErrorText role="alert" className="text-sm">
          {alert}
        </ErrorText>
      ) : null}
    </div>
  );
}

/**
 * The models one connection could add from what its provider keeps for this
 * service, each on a row with a button that adds it, and what adding costs.
 * Adding verifies that one model with the connection's saved key, which uses
 * one hourly check and can take a minute; nothing is added without the click.
 * `add` answers the connection as saved, or nothing when the answer was
 * overtaken by another change. The group is marked for the Models page's
 * landing (`useNewModelsLanding`), as new where it holds a new model.
 */
export function OfferedModels({
  offer,
  add,
  onAdded,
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
  disabled?: boolean;
  /**
   * The group's title. Left out, it says the models are also available on
   * the connection, as under a connection's own models in Settings → Models.
   * `null` shows none, for a list whose own title says what these are; the
   * connection's name still names the group for assistive technology.
   */
  heading?: string | null;
  /** Whether a model is new (`newModels`), which marks it New. */
  isNew?: (model: string) => boolean;
  className?: string;
  /** Names each model's Add (`data-focus`), for focus to go to once it is drawn anew. */
  focusName?: (model: string) => string;
  /**
   * Tighter rows, with what adding costs after them, for a list that shares
   * a small panel with other choices, as in the composer's run settings.
   */
  compact?: boolean;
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
  const Group = compact ? CompactGroup : SettingsOfferedGroup;
  const Row = compact ? CompactRow : SettingsOfferedRow;
  return (
    <Group
      label={title ?? offer.connection_name}
      title={title}
      marked={models.some((model) => isNew?.(model)) ? 'new' : ''}
      className={className}
      hint={t(full ? 'connections.kept.full' : 'connections.kept.hint')}
      status={adding ? t('connections.kept.verifying', { model: adding }) : null}
      alert={failure ? t(failure.key, failure.values) : null}
    >
      {models.map((model) => (
        <Row
          key={model}
          model={model}
          fresh={Boolean(isNew?.(model))}
          adding={adding}
          disabled={disabled || full}
          focus={focusName?.(model)}
          onAdd={() => void addOne(model)}
        />
      ))}
    </Group>
  );
}
