'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type {
  KeptModelOffer,
  ModelConnection,
  ModelConnectionList,
} from '@/lib/api/modelConnections';
import { ModelConnectionCard, cardFocus, type Refreshed } from './ModelConnectionCard';
import { ModelConnectionForm } from './ModelConnectionForm';
import { ModelSignInCard } from './ModelSignInButton';
import { Disclosing, DisclosingSlot } from '@/components/ui/Disclosing';
import {
  DisclosureChevron,
  SettingsGroup,
  SettingsLoading,
  SettingsRow,
  SettingsSection,
} from './layout';
import {
  MODEL_CONNECTIONS_ANCHOR,
  MODEL_CONNECTIONS_REQUESTED,
  NEW_MODELS_ANCHOR,
} from './navigation';
import { setAsideModels, useNewModelsLanding } from './newModels';
import { useConnectionList, type ConnectionList } from './useConnectionList';
import { useKeptModels } from './useKeptModels';
import { useLostCard } from './useLostCard';
import '@/lib/i18n/dictionaries/modelConnections';

const SECTION_ID = 'settings-connections';
const BODY_ID = 'settings-connections-body';

const ADD_CLASS = 'ui-button ui-button-secondary [@media(pointer:coarse)]:min-h-11';

/**
 * What `connection` is offered. A model any connection lists is left out, so one just added goes
 * before the offers are read again.
 */
function offerFor(
  offers: KeptModelOffer[],
  list: ModelConnectionList,
  connection: ModelConnection,
): KeptModelOffer | undefined {
  const offer = offers.find((item) => item.connection_id === connection.id);
  if (!offer) return undefined;
  const listed = new Set(list.connections.flatMap((item) => item.models));
  const models = offer.models.filter((model) => !listed.has(model));
  if (models.length === 0) return undefined;
  return { ...offer, models, room: list.max_models - connection.models.length };
}

const isAvailable = (list: ModelConnectionList) => list.configured && list.enabled;

/**
 * Whether one of the owner's connections could take a model the provider keeps for this service.
 */
function anyOfferable(list: ModelConnectionList) {
  return (
    isAvailable(list) &&
    list.connections.some(
      (connection) => connection.enabled && connection.has_api_key && connection.relayed === true,
    )
  );
}

/**
 * The section opens from its heading, or when the address or a link names it. Once drawn, the body
 * stays mounted while folded, so folding loses neither a half-filled form nor a save in flight.
 */
function useFold(folded: boolean) {
  const [open, setOpen] = useState(!folded);
  const [drawn, setDrawn] = useState(!folded);
  const reveal = useCallback(() => {
    setOpen(true);
    setDrawn(true);
    const section = document.getElementById(SECTION_ID)?.closest('section');
    section?.scrollIntoView?.({ block: 'start' });
  }, []);
  useEffect(() => {
    const named = () => {
      if ([MODEL_CONNECTIONS_ANCHOR, NEW_MODELS_ANCHOR].includes(window.location.hash)) reveal();
    };
    named();
    window.addEventListener('hashchange', named);
    window.addEventListener(MODEL_CONNECTIONS_REQUESTED, reveal);
    return () => {
      window.removeEventListener('hashchange', named);
      window.removeEventListener(MODEL_CONNECTIONS_REQUESTED, reveal);
    };
  }, [reveal]);
  const toggle = () => {
    setOpen((current) => !current);
    setDrawn(true);
  };
  return { open, drawn, toggle, reveal };
}

/** Where Add connection is drawn: the page's header (`slot`), or here without one. */
function AddPlace({ slot, children }: { slot?: HTMLElement | null; children: React.ReactNode }) {
  if (!children) return null;
  if (slot === undefined) return <div className="mt-3">{children}</div>;
  return slot ? createPortal(children, slot) : null;
}

function ListState({
  failed,
  loading,
  unavailable,
  onRetry,
}: {
  failed: boolean;
  loading: boolean;
  unavailable: boolean;
  onRetry: () => void;
}) {
  const t = useT();
  return (
    <>
      {failed ? (
        <div role="alert" className="mt-3 flex flex-wrap items-center gap-3 text-[13px] leading-5">
          <ErrorText as="span">{t('connections.loadError')}</ErrorText>
          <button
            type="button"
            className="ui-button ui-button-secondary min-h-8 [@media(pointer:coarse)]:min-h-11"
            onClick={onRetry}
          >
            {t('common.retry')}
          </button>
        </div>
      ) : null}
      {loading ? <SettingsLoading>{t('common.loading')}</SettingsLoading> : null}
      {unavailable ? (
        <p className="mt-3 text-[13px] leading-5 text-secondary">{t('connections.unavailable')}</p>
      ) : null}
    </>
  );
}

/**
 * The connections themselves. `adding` is an Add connection pressed before they were drawn: the
 * form opens once the list is read.
 */
function Connections({
  list: { data, setData, failed, reread, operate, current },
  offers,
  actionSlot,
  adding,
  onAdding,
}: {
  list: ConnectionList;
  offers: KeptModelOffer[];
  actionSlot?: HTMLElement | null;
  adding: boolean;
  /** Add connection was pressed, or the press `adding` stands for was taken up. */
  onAdding: (pressed: boolean) => void;
}) {
  const t = useT();
  /** The connection in the form, by id: the form is given the version now listed. */
  const [editing, setEditing] = useState<string | null>(null);
  const edited = data?.connections.find((item) => item.id === editing);
  // Closing the form returns focus to the control that opened it, on its card as redrawn.
  const addButton = useRef<HTMLButtonElement>(null);
  const editButtons = useRef(new Map<string, HTMLButtonElement>());
  const opener = useRef<{ edited?: string } | null>(null);
  const closeForm = () => {
    opener.current = { edited: edited?.id };
    setEditing(null);
  };
  useEffect(() => {
    const from = opener.current;
    if (editing !== null || !from) return;
    opener.current = null;
    const edit = from.edited ? editButtons.current.get(from.edited) : undefined;
    (edit ?? addButton.current)?.focus();
  }, [editing]);
  // `refocus` names, by `data-focus`, the controls to focus once the cards are redrawn: the first
  // that can take it, else Add connection. Focus the owner moved meanwhile stays.
  const cards = useRef<HTMLDivElement>(null);
  const [refocus, setRefocus] = useState<string[] | null>(null);
  useEffect(() => {
    if (!refocus) return;
    setRefocus(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const controls = [...(cards.current?.querySelectorAll<HTMLElement>('[data-focus]') ?? [])];
    const target = refocus
      .map((name) =>
        controls.find(
          (control) =>
            control.dataset.focus === name &&
            !control.matches(':disabled') &&
            !control.closest('[hidden]'),
        ),
      )
      .find(Boolean);
    (target ?? addButton.current)?.focus();
  }, [refocus]);
  const lost = useLostCard(data?.connections, editing, setRefocus);
  const { gone } = lost;
  useEffect(() => {
    if (!gone?.edited) return;
    // Focus that was in the form goes to Add connection; anywhere else, it stays.
    if (document.activeElement === document.body) opener.current = {};
    setEditing(null);
  }, [gone]);
  // Kept here because a card is redrawn for each version of its connection.
  const [refreshed, setRefreshed] = useState<Record<string, Refreshed | null>>({});
  const [opened, setOpened] = useState<Record<string, Record<string, boolean>>>({});
  const [setAside] = useState(setAsideModels);
  const isNew = (model: string) => !setAside.includes(model);
  useNewModelsLanding(cards);

  /** Only a create adds a card: an edit's answer never brings back one deleted meanwhile. */
  function saved(connection: ModelConnection, { created = false } = {}) {
    setData((current) => {
      if (!current) return current;
      const exists = current.connections.some((item) => item.id === connection.id);
      if (!exists && !created) return current;
      const connections = exists
        ? current.connections.map((item) => (item.id === connection.id ? connection : item))
        : [...current.connections, connection];
      return { ...current, connections };
    });
  }

  /** `null` once another action on that card starts. */
  function noteRefreshed(id: string, note: Refreshed | null) {
    setRefreshed((current) => (note || current[id] ? { ...current, [id]: note } : current));
  }

  const available = Boolean(data && isAvailable(data));
  useEffect(() => {
    if (!adding || !available) return;
    setEditing((current) => current ?? 'new');
    onAdding(false);
  }, [adding, available, onAdding]);
  const add =
    available && !editing ? (
      <button
        ref={addButton}
        type="button"
        className={ADD_CLASS}
        onClick={() => {
          // The section may be folded shut: the form opens inside it.
          onAdding(true);
          setEditing('new');
        }}
      >
        {t('connections.add')}
      </button>
    ) : null;
  return (
    <>
      <AddPlace slot={actionSlot}>{add}</AddPlace>
      <ListState
        failed={failed}
        loading={!data && !failed}
        unavailable={Boolean(data) && !available}
        onRetry={() => reread()}
      />
      <ModelSignInCard
        list={data}
        editing={editing !== null}
        current={current}
        onChanged={() => reread()}
      />
      <DisclosingSlot>
        {data && (editing === 'new' || edited) ? (
          <ModelConnectionForm
            key={editing}
            connection={edited}
            maxModels={data.max_models}
            operate={operate}
            onSaved={(connection) => {
              if (connection) saved(connection, { created: editing === 'new' });
              closeForm();
            }}
            onCancel={closeForm}
          />
        ) : null}
      </DisclosingSlot>
      {gone ? (
        <p role="status" className="mt-3 text-[13px] leading-5 text-secondary">
          {t('connections.gone', { name: gone.name })}
        </p>
      ) : null}
      {data?.connections.length === 0 && !editing ? (
        <SettingsGroup>
          <SettingsRow description={t('connections.empty')} />
        </SettingsGroup>
      ) : null}
      <div ref={cards} onFocus={lost.onFocus} onBlur={lost.onBlur}>
        {data?.connections.map((connection, index, all) => (
          <ModelConnectionCard
            key={`${connection.id}:${connection.updated_at}`}
            connection={connection}
            available={available && !editing}
            operate={operate}
            refreshed={refreshed[connection.id]}
            offer={offerFor(offers, data, connection)}
            isNew={isNew}
            opened={opened[connection.id]}
            onOpen={(model, open) =>
              setOpened((current) => ({
                ...current,
                [connection.id]: { ...current[connection.id], [model]: open },
              }))
            }
            editRef={(button) => {
              if (button) editButtons.current.set(connection.id, button);
              else editButtons.current.delete(connection.id);
            }}
            onEdit={() => setEditing(connection.id)}
            onChange={(changed) => saved(changed)}
            onRefreshed={(note) => noteRefreshed(connection.id, note)}
            onRefocus={(...controls) => setRefocus(cardFocus(connection.id, ...controls))}
            onDelete={() => {
              lost.onBlur();
              // The next card's first action, else the one before's, else Add connection.
              const neighbour = all[index + 1] ?? all[index - 1];
              setRefocus(neighbour ? cardFocus(neighbour.id) : []);
              setData((current) => {
                if (!current) return current;
                return {
                  ...current,
                  connections: current.connections.filter((item) => item.id !== connection.id),
                };
              });
              if (editing === connection.id) setEditing(null);
            }}
          />
        ))}
      </div>
    </>
  );
}

interface SectionProps {
  /** `null` until it is known: nothing is drawn, while the lists are read. */
  folded?: boolean | null;
  actionSlot?: HTMLElement | null;
  /** Called once the section has its length: folded, or its lists answered or failed. */
  onSettled?: () => void;
}

/**
 * The owner's own connections, as a section of the Models page. `folded` starts it as its label
 * alone, for a deployment that provides models; arriving late, it does not close an open section.
 * `actionSlot` is the header element Add connection is drawn into.
 */
export function ModelConnectionsSettings(props: SectionProps) {
  const account = useSignedInAccount();
  // Another account starts anew, with nothing read for this one.
  return <AccountConnections key={account ?? ''} account={account} {...props} />;
}

/**
 * Reads both lists as soon as it mounts. What the provider keeps depends on the connections, which
 * the server reads itself: it is asked without waiting for them, and once they are here only while
 * one of them could take such a model.
 */
function AccountConnections({
  account,
  folded = false,
  ...section
}: SectionProps & { account: string | undefined }) {
  const list = useConnectionList(account);
  const asking = !list.data || anyOfferable(list.data);
  const { offers, answered } = useKeptModels(asking, account);
  if (folded === null) return null;
  return (
    <ConnectionsSection
      {...section}
      folded={folded}
      list={list}
      offers={offers}
      read={list.failed || (list.data !== null && (answered || !asking))}
    />
  );
}

function ConnectionsSection({
  folded,
  list,
  offers,
  read,
  actionSlot,
  onSettled,
}: SectionProps & {
  folded: boolean;
  list: ConnectionList;
  offers: KeptModelOffer[];
  /** Both lists have answered, or the connections failed. */
  read: boolean;
}) {
  const t = useT();
  const { open, drawn, toggle, reveal } = useFold(folded);
  const settled = read || !drawn;
  useEffect(() => {
    if (settled) onSettled?.();
  }, [settled, onSettled]);
  const [adding, setAdding] = useState(false);
  const onAdding = useCallback(
    (pressed: boolean) => {
      setAdding(pressed && !drawn);
      if (pressed) reveal();
    },
    [drawn, reveal],
  );
  const title = folded ? (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={BODY_ID}
      onClick={toggle}
      className="ui-focus-ring ui-press-wide -mx-1.5 inline-flex min-h-8 items-center gap-1.5 rounded-md px-1.5 text-left hover:text-foreground [@media(pointer:coarse)]:min-h-11"
    >
      {t('connections.title')}
      <DisclosureChevron open={open} />
    </button>
  ) : (
    t('connections.title')
  );
  return (
    <>
      <Disclosing open={open}>
        <SettingsSection
          id={SECTION_ID}
          className="min-w-0 scroll-mt-4"
          title={title}
          description={open ? t('connections.description') : undefined}
        >
          <div id={BODY_ID} data-disclosure-body="" hidden={!open}>
            {drawn ? (
              <Connections
                list={list}
                offers={offers}
                actionSlot={actionSlot}
                adding={adding}
                onAdding={onAdding}
              />
            ) : null}
          </div>
        </SettingsSection>
      </Disclosing>
      {drawn ? null : (
        <AddPlace slot={actionSlot ?? null}>
          <button type="button" className={ADD_CLASS} onClick={() => onAdding(true)}>
            {t('connections.add')}
          </button>
        </AddPlace>
      )}
    </>
  );
}
