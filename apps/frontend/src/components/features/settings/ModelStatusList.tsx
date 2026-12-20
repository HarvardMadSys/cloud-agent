'use client';

import { effortList } from '@/components/features/agents/composer/effort';
import { useT } from '@/components/providers';
import type { ModelEffortOfferApi } from '@/lib/api/agents/config';
import type { ModelStatus } from '@/lib/api/modelConnections';
import type { Translator } from '@/lib/i18n/translate';
import { connectionAgentNames } from './modelConnectionDisplay';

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

function offerGroups(status: ModelStatus): OfferGroup[] {
  const groups: OfferGroup[] = [];
  for (const runtime of status.runtimes) {
    const offer = offerGroup(status.agent_efforts?.[runtime]);
    const same = groups.find(
      (group) => group.kind === offer.kind && group.levels.join() === offer.levels.join(),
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
 * naming the levels or why Auto is all; else one line for each group of
 * agents offered the same.
 */
function effortLines(status: ModelStatus, t: Translator): string[] {
  const groups = offerGroups(status);
  if (groups.length === 1) {
    const [only] = groups;
    return [
      only.kind === 'levels'
        ? t('connections.effortLevels', { levels: effortList(only.levels, t) })
        : t(AUTO_ONLY[only.kind]),
    ];
  }
  return groups.map((group) =>
    t('connections.effortAgents', {
      agents: connectionAgentNames(group.agents),
      levels: group.kind === 'levels' ? effortList(group.levels, t) : t('effort.autoOnly'),
    }),
  );
}

/**
 * Each saved model, the agents it works with and the reasoning levels each is
 * offered, the same the composer offers. Every saved model was verified before
 * it was saved; which APIs the provider offers, and how each agent reaches it,
 * are the platform's concern and are not shown here.
 */
export function ModelStatusList({
  statuses,
  detail,
  notUsable,
}: {
  statuses: ModelStatus[];
  /** One more line under a model, such as its listed prices; `null` adds none. */
  detail?: (model: string) => string | null;
  /** What a model no agent can use says, in place of the owner's own advice. */
  notUsable?: string;
}) {
  const t = useT();
  return (
    <ul className="mt-3 divide-y divide-border">
      {statuses.map((status) => (
        <li key={status.model} className="py-2">
          <p className="break-all font-mono text-[13px]">{status.model}</p>
          <p className={`text-xs ${status.runtimes.length ? 'text-muted' : 'text-status-warning'}`}>
            {status.runtimes.length
              ? t('connections.agents', { agents: connectionAgentNames(status.runtimes) })
              : (notUsable ?? t('connections.notUsable'))}
          </p>
          {effortLines(status, t).map((line) => (
            <p key={line} className="text-xs text-muted">
              {line}
            </p>
          ))}
          {detail?.(status.model) ? (
            <p className="text-xs text-muted">{detail(status.model)}</p>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
