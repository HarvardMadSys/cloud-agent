'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import {
  listModelConnections,
  type KeptModelOffer,
  type ModelConnection,
  type ModelConnectionList,
} from '@/lib/api/modelConnections';
import { ModelConnectionCard, cardFocus, type Refreshed } from './ModelConnectionCard';
import { ModelConnectionForm } from './ModelConnectionForm';
import { ModelSignInCard } from './ModelSignInButton';
import { ConnectionOps, type Operate, type Settlement } from './connectionOps';
import { ChevronIcon } from './icons';
import {
  MODEL_CONNECTIONS_ANCHOR,
  MODEL_CONNECTIONS_REQUESTED,
  NEW_MODELS_ANCHOR,
} from './navigation';
import { setAsideModels, useNewModelsLanding } from './newModels';
import { useKeptModels } from './useKeptModels';
import { announceModelConnectionsChanged } from '../agents/composer/modelConnectionEvents';
import { ErrorText } from '@/components/ui/ErrorText';

const BODY_ID = 'settings-connections-body';

/**
 * What `connection` is offered, as the list now stands: a model any of the
 * owner's connections lists is not offered again, so one just added or saved
 * goes at once, before the offers are read again.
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

/**
 * Whether one of the owner's connections could take a model the provider
 * keeps for this service. Read from the connections themselves, so a save
 * that makes one eligible (created, moved to the provider, enabled) counts at
 * once: its answer says whether it is relayed.
 */
function anyOfferable(list: ModelConnectionList | null) {
  return Boolean(
    list?.connections.some(
      (connection) => connection.enabled && connection.has_api_key && connection.relayed === true,
    ),
  );
}

/**
 * What each card is offered from the models the provider keeps for this
 * service: asked only while a connection could take one and can be edited.
 */
function useCardOffers(list: ModelConnectionList | null, available: boolean) {
  const offers = useKeptModels(available && anyOfferable(list));
  return (connection: ModelConnection) => (list ? offerFor(offers, list, connection) : undefined);
}

/**
 * Whether the section's body shows, and whether it has been drawn at all. A
 * folded section opens from its heading, and when the address names it, or
 * the new models in it, or a link asks for it: that is how "set up your own
 * connection" lands on the form's side of the fold, on a page it navigates
 * to and on one already drawn. Once drawn the body stays, hidden while
 * folded, so folding loses neither a half-filled form nor a save still on
 * its way.
 */
function useFold(folded: boolean) {
  const [open, setOpen] = useState(!folded);
  const [drawn, setDrawn] = useState(!folded);
  const section = useRef<HTMLElement>(null);
  useEffect(() => {
    const reveal = () => {
      setOpen(true);
      setDrawn(true);
      section.current?.scrollIntoView?.({ block: 'start' });
    };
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
  }, []);
  const toggle = () => {
    setOpen((current) => !current);
    setDrawn(true);
  };
  return { open, drawn, toggle, section };
}

/** The connections themselves: read when first drawn, so a section never opened asks nothing. */
function Connections() {
  const t = useT();
  const [data, setData] = useState<ModelConnectionList | null>(null);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const [editing, setEditing] = useState<ModelConnection | 'new' | null>(null);
  // Opening the form removes Add connection, or disables every card's Edit,
  // and closing it removes the form: focus would fall to the page each time.
  // The form takes focus when it opens; when it closes, focus goes back to
  // the control that opened it, on its card as drawn for the saved version.
  const addButton = useRef<HTMLButtonElement>(null);
  const editButtons = useRef(new Map<string, HTMLButtonElement>());
  const opener = useRef<{ edited?: string } | null>(null);
  const closeForm = () => {
    opener.current = { edited: editing === 'new' ? undefined : editing?.id };
    setEditing(null);
  };
  useEffect(() => {
    const from = opener.current;
    if (editing !== null || !from) return;
    opener.current = null;
    const edit = from.edited ? editButtons.current.get(from.edited) : undefined;
    (edit ?? addButton.current)?.focus();
  }, [editing]);
  // A card's action can take its control away: its answer draws the card
  // anew, a confirmation closes, a delete removes the card. `refocus` names,
  // by `data-focus`, the controls to give focus to once the cards are drawn:
  // the first that can take it does, else Add connection. Focus the owner
  // moved elsewhere meanwhile stays.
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
  // A card is drawn anew for each version of its connection, which clears
  // what it said about the one before; a refresh's answer is such a version,
  // so what the refresh found is kept here, by connection.
  const [refreshed, setRefreshed] = useState<Record<string, Refreshed | null>>({});
  // So is whether a card's Details is open: a refresh is made from there.
  const [details, setDetails] = useState<Record<string, boolean>>({});
  // New is what the composer's run settings mark New: offered, and not yet
  // seen there in this browser.
  const [setAside] = useState(setAsideModels);
  const isNew = (model: string) => !setAside.includes(model);
  useNewModelsLanding(cards);
  // Answers about one connection apply only when nothing else touched it
  // meanwhile; otherwise the list is re-read once they all settle.
  const ops = useRef(new ConnectionOps());
  const operate = useCallback<Operate>(async (id, action) => {
    const ticket = ops.current.begin(id);
    let outcome: Settlement | undefined;
    try {
      const value = await action();
      outcome = ops.current.settle(ticket);
      return outcome === 'apply' ? value : undefined;
    } catch (cause) {
      outcome = ops.current.settle(ticket);
      throw cause;
    } finally {
      if (outcome === 'refresh') setReload((value) => value + 1);
      // A failed response may still have committed; ask the server again.
      announceModelConnectionsChanged();
    }
  }, []);

  useEffect(() => {
    let active = true;
    const version = ops.current.version;
    setFailed(false);
    void listModelConnections()
      .then((value) => {
        if (!active) return;
        if (version !== ops.current.version) {
          setReload((current) => current + 1);
          return;
        }
        // A later mutation can be queued in the same React batch.
        setData((current) => (version === ops.current.version ? value : current));
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
    };
  }, [reload]);

  /**
   * A connection as the server answered it. Only a create adds a card: an
   * edit's answer replaces the card it is for, and never brings back one
   * deleted meanwhile.
   */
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

  /** What a card's refresh found, or `null` once another action on that card starts. */
  function noteRefreshed(id: string, note: Refreshed | null) {
    setRefreshed((current) => (note || current[id] ? { ...current, [id]: note } : current));
  }

  const available = Boolean(data?.configured && data.enabled);
  const offerOf = useCardOffers(data, available);
  return (
    <>
      <p className="mt-1.5 max-w-2xl text-sm leading-6 text-secondary">
        {t('connections.description')}
      </p>
      {failed ? (
        <div role="alert" className="mt-3 flex flex-wrap items-center gap-3 text-sm">
          <ErrorText as="span">{t('connections.loadError')}</ErrorText>
          <button
            type="button"
            className="ui-button ui-button-secondary min-h-11"
            onClick={() => setReload((value) => value + 1)}
          >
            {t('common.retry')}
          </button>
        </div>
      ) : null}
      {!data && !failed ? <p className="mt-3 text-sm text-muted">{t('common.loading')}</p> : null}
      {data && !available ? (
        <p className="mt-3 text-sm text-secondary">{t('connections.unavailable')}</p>
      ) : null}
      <ModelSignInCard
        list={data}
        editing={editing !== null}
        onChanged={() => setReload((value) => value + 1)}
      />
      {available && !editing ? (
        <button
          ref={addButton}
          type="button"
          className="ui-button ui-button-secondary mt-4 min-h-11"
          onClick={() => setEditing('new')}
        >
          {t('connections.add')}
        </button>
      ) : null}
      {editing && data ? (
        <ModelConnectionForm
          key={editing === 'new' ? 'new' : editing.id}
          connection={editing === 'new' ? undefined : editing}
          maxModels={data.max_models}
          operate={operate}
          onSaved={(connection) => {
            if (connection) saved(connection, { created: editing === 'new' });
            closeForm();
          }}
          onCancel={closeForm}
        />
      ) : null}
      {data?.connections.length === 0 && !editing ? (
        <p className="mt-4 text-sm text-secondary">{t('connections.empty')}</p>
      ) : null}
      <div ref={cards} className="mt-4 space-y-3">
        {data?.connections.map((connection, index, all) => (
          <ModelConnectionCard
            key={`${connection.id}:${connection.updated_at}`}
            connection={connection}
            available={available && !editing}
            operate={operate}
            refreshed={refreshed[connection.id]}
            offer={offerOf(connection)}
            isNew={isNew}
            details={Boolean(details[connection.id])}
            onDetails={(open) => setDetails((current) => ({ ...current, [connection.id]: open }))}
            editRef={(button) => {
              if (button) editButtons.current.set(connection.id, button);
              else editButtons.current.delete(connection.id);
            }}
            onEdit={() => setEditing(connection)}
            onChange={(changed) => saved(changed)}
            onRefreshed={(note) => noteRefreshed(connection.id, note)}
            onRefocus={(...controls) => setRefocus(cardFocus(connection.id, ...controls))}
            onDelete={() => {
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
              if (editing !== 'new' && editing?.id === connection.id) setEditing(null);
            }}
          />
        ))}
      </div>
    </>
  );
}

/**
 * The owner's own connections. `folded` is for a deployment that provides
 * models: the section then starts as its heading alone. A section already
 * open stays open if `folded` arrives late; it only gains the heading's fold.
 */
export function ModelConnectionsSettings({ folded = false }: { folded?: boolean }) {
  const t = useT();
  const { open, drawn, toggle, section } = useFold(folded);
  return (
    <section
      ref={section}
      aria-labelledby="settings-connections"
      className="ui-card mt-4 min-w-0 scroll-mt-4 bg-surface p-4 sm:p-5"
    >
      <h2 id="settings-connections" className="text-base font-semibold">
        {folded ? (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={BODY_ID}
            onClick={toggle}
            className="ui-focus-ring -mx-2 -my-1.5 flex min-h-11 w-[calc(100%+1rem)] items-center gap-2 rounded-lg px-2 text-left hover:bg-surface-hover"
          >
            <ChevronIcon
              className={`h-4 w-4 shrink-0 text-muted transition-transform ${open ? 'rotate-90' : ''}`}
            />
            {t('connections.title')}
          </button>
        ) : (
          t('connections.title')
        )}
      </h2>
      {/* Folded, the heading is a button that reaches past its own line. */}
      <div id={BODY_ID} hidden={!open} className={folded ? 'pt-2' : undefined}>
        {drawn ? <Connections /> : null}
      </div>
    </section>
  );
}
