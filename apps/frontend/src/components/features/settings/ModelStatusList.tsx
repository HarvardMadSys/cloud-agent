'use client';

import type { ReactNode } from 'react';
import { effortList } from '@/components/features/agents/composer/effort';
import { useT } from '@/components/providers';
import type { ModelEffortOfferApi } from '@/lib/api/agents/config';
import type { ModelStatus } from '@/lib/api/modelConnections';
import type { Translator } from '@/lib/i18n/translate';
import { connectionAgentNames, unavailableLines } from './modelConnectionDisplay';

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
 * the levels are left out, for a page that shows them on request
 * (`ModelEffortList`). `action` adds a control under a model's lines, such as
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

/**
 * Each model's reasoning levels alone, as `ModelStatusList` gives them: for a
 * page that lists the models and shows their levels on request. A model no
 * agent can use is offered none, and is left out.
 */
export function ModelEffortList({ statuses }: { statuses: ModelStatus[] }) {
  return (
    <ul className="divide-y divide-border">
      {statuses
        .filter((status) => status.runtimes.length > 0)
        .map((status) => (
          <li key={status.model} className="py-2">
            <p className="break-all font-mono text-[13px]">{status.model}</p>
            <EffortLines status={status} />
          </li>
        ))}
    </ul>
  );
}
