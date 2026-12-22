'use client';

import { useId, type ReactNode } from 'react';
import { effortList } from '@/components/features/agents/composer/effort';
import { useT } from '@/components/providers';
import type { ModelEffortOfferApi } from '@/lib/api/agents/config';
import type { ModelStatus } from '@/lib/api/modelConnections';
import type { Translator } from '@/lib/i18n/translate';
import { DisclosureChevron, SettingsGroup, SettingsRow, StatusText } from './layout';
import { agentLines, connectionAgentNames, unavailableLines } from './modelConnectionDisplay';

/** Agents offered the same: the same levels, or Auto alone for the same kind of reason. */
interface OfferGroup {
  kind: 'levels' | 'none' | 'cannotSend' | 'unknown';
  levels: string[];
  agents: string[];
}

function offerGroup(offer: ModelEffortOfferApi | undefined): Omit<OfferGroup, 'agents'> {
  if (offer?.status === 'supported' && offer.levels.length) {
    return { kind: 'levels', levels: offer.levels };
  }
  if (offer?.status !== 'unsupported') return { kind: 'unknown', levels: [] };
  return { kind: offer.reason === 'agent_cannot_express' ? 'cannotSend' : 'none', levels: [] };
}

/** With `anyReason`, every agent offered Auto alone is in one group. */
function offerGroups(status: ModelStatus, anyReason = false): OfferGroup[] {
  const groups: OfferGroup[] = [];
  for (const runtime of status.runtimes) {
    const offer = offerGroup(status.agent_efforts?.[runtime]);
    const same = groups.find(
      (group) =>
        (anyReason && group.kind !== 'levels' && offer.kind !== 'levels') ||
        (group.kind === offer.kind && group.levels.join() === offer.levels.join()),
    );
    if (same) same.agents.push(runtime);
    else groups.push({ ...offer, agents: [runtime] });
  }
  return groups;
}

const AUTO_ONLY = {
  none: 'connections.effortNone',
  cannotSend: 'connections.effortCannotSend',
  unknown: 'connections.effortUnknown',
} as const;

/**
 * The reasoning levels a model runs at, as the composer offers them: Auto,
 * then the levels its provider declares for the API an agent's turn calls
 * that the agent can send. One line when every agent is offered the same,
 * naming the levels, or why Auto is all where every agent has the same
 * reason; else one line for each group of agents offered the same levels.
 * Such a line says Auto only, not why, so it groups every agent offered Auto
 * alone.
 */
function effortLines(status: ModelStatus, t: Translator): string[] {
  const [only, ...others] = offerGroups(status);
  if (only && !others.length && only.kind !== 'levels') return [t(AUTO_ONLY[only.kind])];
  const groups = offerGroups(status, true);
  if (groups.length === 1) {
    const levels = groups[0].kind === 'levels' ? effortList(groups[0].levels, t) : null;
    return [t('connections.effortLevels', { levels: levels ?? t('effort.autoOnly') })];
  }
  return groups.map((group) =>
    t('connections.effortAgents', {
      agents: connectionAgentNames(group.agents),
      levels: group.kind === 'levels' ? effortList(group.levels, t) : t('effort.autoOnly'),
    }),
  );
}

/**
 * Each saved model, the agents it works with, why the others cannot use it,
 * and the reasoning levels each is offered, the same the composer offers.
 * Every saved model was verified before it was saved; how each agent reaches
 * it is the platform's concern and is not shown here, but an agent left out
 * names the API checks it needed that did not pass (#1684). Without `efforts`
 * the levels are left out. `action` adds a control under a model's lines, such as
 * its Re-check; `focus` names each model's row (`data-focus`), which can then
 * take focus from script, for a control on it that an answer took away.
 */
export function ModelStatusList({
  statuses,
  detail,
  notUsable,
  efforts = true,
  action,
  focus,
}: {
  statuses: ModelStatus[];
  /** One more line under a model, such as its listed prices; `null` adds none. */
  detail?: (model: string) => string | null;
  /** What a model no agent can use says, in place of the owner's own advice. */
  notUsable?: string;
  efforts?: boolean;
  /** A control for one model's row; `null` adds none. */
  action?: (status: ModelStatus) => ReactNode;
  /** A model's row's `data-focus`; without it no row takes focus. */
  focus?: (model: string) => string;
}) {
  const t = useT();
  return (
    <ul className="mt-3 divide-y divide-border">
      {statuses.map((status) => (
        <li
          key={status.model}
          className="py-2"
          data-focus={focus?.(status.model)}
          tabIndex={focus ? -1 : undefined}
        >
          <p className="break-all font-mono text-[13px]">{status.model}</p>
          <p
            className={`text-xs ${status.runtimes.length ? 'text-secondary' : 'text-status-warning'}`}
          >
            {status.runtimes.length
              ? t('connections.agents', { agents: connectionAgentNames(status.runtimes) })
              : (notUsable ?? t('connections.notUsable'))}
          </p>
          {unavailableLines(status, t).map((line) => (
            <p key={line} className="text-xs text-secondary">
              {line}
            </p>
          ))}
          {efforts ? <EffortLines status={status} /> : null}
          {detail?.(status.model) ? (
            <p className="text-xs text-secondary">{detail(status.model)}</p>
          ) : null}
          {action?.(status)}
        </li>
      ))}
    </ul>
  );
}

function EffortLines({ status }: { status: ModelStatus }) {
  const t = useT();
  return (
    <>
      {effortLines(status, t).map((line) => (
        <p key={line} className="text-xs text-secondary">
          {line}
        </p>
      ))}
    </>
  );
}

/** The agents a model was checked for and does not work with. */
function missingAgents(status: ModelStatus): string[] {
  return Object.keys(status.unavailable ?? {}).filter(
    (runtime) => !status.runtimes.includes(runtime),
  );
}

/** Whether a model's row starts open: some agent cannot use it, so the row has something to say. */
function opensByDefault(status: ModelStatus): boolean {
  return !status.runtimes.length || missingAgents(status).length > 0;
}

/** A model's agents in a few words: all of them, or the ones it works with. */
function AgentSummary({ status }: { status: ModelStatus }) {
  const t = useT();
  if (!status.runtimes.length) {
    return <StatusText tone="warning">{t('connections.summary.none')}</StatusText>;
  }
  const agents = connectionAgentNames(status.runtimes);
  // Only a verification's answer names the agents left out: without one, the
  // row names the agents it knows and does not claim they are all of them.
  if (status.unavailable === undefined || status.status !== 'ready') {
    return <StatusText tone="success">{agents}</StatusText>;
  }
  if (!missingAgents(status).length) {
    return <StatusText tone="success">{t('connections.summary.all')}</StatusText>;
  }
  return (
    <StatusText tone="warning">
      {status.runtimes.length === 1 ? t('connections.summary.only', { agents }) : agents}
    </StatusText>
  );
}

function ModelRow({
  status,
  open,
  onOpen,
  action,
  focus,
}: {
  status: ModelStatus;
  open: boolean;
  onOpen: (open: boolean) => void;
  action?: ReactNode;
  focus?: string;
}) {
  const t = useT();
  const id = useId();
  const lines = agentLines(status, t);
  const details = (
    <div id={id} className="space-y-3 text-[13px] leading-5">
      {status.runtimes.length ? null : (
        <p className="max-w-lg text-pretty text-status-warning">{t('connections.notUsable')}</p>
      )}
      {lines.length ? (
        <dl className="grid grid-cols-[minmax(0,7rem)_minmax(0,1fr)] gap-x-4 gap-y-1">
          {lines.map((line) => (
            <div key={line.runtime} className="contents">
              <dt className="break-words text-secondary">{line.name}</dt>
              <dd
                className={`text-pretty break-words ${line.works ? 'text-foreground/80' : 'text-status-warning'}`}
              >
                {line.works
                  ? t('connections.agentWorks')
                  : line.reason || t('connections.agentUnavailable')}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
      {status.runtimes.length ? (
        <div className="text-secondary">
          {effortLines(status, t).map((line) => (
            <p key={line} className="max-w-lg text-pretty">
              {line}
            </p>
          ))}
        </div>
      ) : null}
      {action ? <div>{action}</div> : null}
    </div>
  );
  return (
    <li
      data-focus={focus}
      tabIndex={focus ? -1 : undefined}
      className="focus:outline-none focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus"
    >
      <SettingsRow fill mono title={status.model} details={open ? details : undefined}>
        <AgentSummary status={status} />
        <button
          type="button"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          // The row shows the model; the button's name says whose details it opens.
          aria-label={t('connections.modelDetails', { model: status.model })}
          onClick={() => onOpen(!open)}
          className="ui-icon-button ui-button-ghost ui-ghost-end ml-auto min-h-8 min-w-8 [--ui-glyph:0.75rem] [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11"
        >
          <DisclosureChevron open={open} />
        </button>
      </SettingsRow>
    </li>
  );
}

/**
 * A connection's saved models on Settings → Models: one row each, the model
 * and in a few words the agents it works with. A row opens in place to one
 * line for each agent (it works, or the API checks it needed that did not
 * pass), the reasoning levels the composer offers, and `action`, such as its
 * Re-check. `opened` is what the owner opened or closed, by model; a row they
 * have not touched starts open where some agent cannot use the model.
 * `focus` names each row (`data-focus`), which can then take focus from
 * script, for a control on it that an answer took away.
 */
export function ModelRows({
  statuses,
  opened,
  onOpen,
  action,
  focus,
}: {
  statuses: ModelStatus[];
  opened?: Record<string, boolean>;
  onOpen: (model: string, open: boolean) => void;
  action?: (status: ModelStatus) => ReactNode;
  focus?: (model: string) => string;
}) {
  if (!statuses.length) return null;
  return (
    <SettingsGroup as="ul">
      {statuses.map((status) => (
        <ModelRow
          key={status.model}
          status={status}
          open={opened?.[status.model] ?? opensByDefault(status)}
          onOpen={(open) => onOpen(status.model, open)}
          action={action?.(status)}
          focus={focus?.(status.model)}
        />
      ))}
    </SettingsGroup>
  );
}
