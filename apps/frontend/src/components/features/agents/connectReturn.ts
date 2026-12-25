import {
  connectGitHub,
  connectGitLab,
  getAgentIntegrations,
  getConnectOutcome,
  type AgentIntegrationProvider,
  type GitHubConnectionApi,
} from '@/lib/api/agents';
import { pause } from '@/lib/api/reconnect';
import { failure, type Message } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { markCallbackUsed, noteCallbackSent } from './githubReturn';

/** What GitHub or GitLab put in the address it sent the owner back to. */
export interface ConnectCallback {
  provider: AgentIntegrationProvider;
  code: string | null;
  state: string | null;
  /** `install`, `update` or `request` after GitHub's install page, which adds it. */
  setup: string | null;
  /** The installation just made. Only compared with what the service lists. */
  installation: string | null;
}

/**
 * How a trip to connect a provider ended. `unlisted`: the App was installed, and GitHub does not
 * list that installation for the owner yet. `requested`: an organization has to approve it first.
 */
export type ConnectOutcome =
  | { kind: 'connected' | 'unlisted' | 'requested' }
  | { kind: 'install'; url: string; alreadyReaches: boolean }
  | { kind: 'failed'; message: Message };

/** How long an answer is waited for before the page also asks whether the connection was saved. */
export const SLOW_ANSWER_MS = 6_000;
/** When a connection that nothing confirms is given up. */
export const GIVE_UP_MS = 60_000;
/** The same after an answer that was lost: the service may still be finishing. */
export const LOST_ANSWER_MS = 10_000;
const CHECK_EVERY_MS = 2_000;
const CHECK_LIMIT_MS = 10_000;
/** The list also names the repositories, which takes long for an owner of many. */
const LIST_LIMIT_MS = 25_000;

const LOST_CODES = new Set([
  'NETWORK_ERROR',
  'TIMEOUT_ERROR',
  'SERVICE_UNAVAILABLE',
  'SERVER_ERROR',
]);

/**
 * How long the service may still save a connection it answered with `cause`, or null when that
 * answer is final.
 */
function mayStillSave(cause: unknown, sentBefore: boolean): number | null {
  if (!(cause instanceof APIError))
    // An answer cut off part way.
    return cause instanceof SyntaxError || cause instanceof TypeError ? LOST_ANSWER_MS : null;
  // The state is spent as the connection starts, so a page reloaded meanwhile is refused.
  if (cause.code === 'oauth_state_invalid') return sentBefore ? LOST_ANSWER_MS : 0;
  return LOST_CODES.has(cause.code) ? LOST_ANSWER_MS : null;
}

/** Whether the service lists the installation GitHub named. */
async function isListed({ provider, installation }: ConnectCallback): Promise<boolean> {
  try {
    const { providers } = await getAgentIntegrations(AbortSignal.timeout(LIST_LIMIT_MS));
    const found = providers.find((entry) => entry.provider === provider);
    return Boolean(
      found?.connected && found.accounts.some((account) => account.id === installation),
    );
  } catch {
    return false;
  }
}

/**
 * How this trip ended if the service has saved it, else null. It is asked about this trip's own
 * state: that the owner is connected may be the work of an earlier one.
 */
async function savedOutcome(
  callback: ConnectCallback,
  state: string,
): Promise<ConnectOutcome | null> {
  const { provider } = callback;
  try {
    const found = await getConnectOutcome(provider, state, AbortSignal.timeout(CHECK_LIMIT_MS));
    if (!found.saved) return null;
    return provider === 'github' ? outcomeOf(found, callback) : { kind: 'connected' };
  } catch {
    return null;
  }
}

function outcomeOf(
  { connections, install_url: url }: Pick<GitHubConnectionApi, 'connections' | 'install_url'>,
  { setup, installation }: ConnectCallback,
): ConnectOutcome {
  if (setup === 'request') return { kind: 'requested' };
  if (setup) {
    // Not asked to install again: for an owner who chose an organization, the App would never be
    // on their own account, and the page would send them round for good.
    const listed = installation
      ? connections.some((entry) => String(entry.installation_id) === installation)
      : connections.length > 0;
    return { kind: listed ? 'connected' : 'unlisted' };
  }
  if (!url) return { kind: 'connected' };
  return { kind: 'install', url, alreadyReaches: connections.length > 0 };
}

async function connect(
  callback: ConnectCallback,
  code: string,
  state: string,
): Promise<ConnectOutcome> {
  if (callback.provider === 'github') return outcomeOf(await connectGitHub(code, state), callback);
  await connectGitLab(code, state);
  return { kind: 'connected' };
}

type Answer = { outcome: ConnectOutcome } | { cause: unknown };

/** The service's answer or, when that is slow or lost, what it has saved. */
async function answerOrSaved(
  callback: ConnectCallback,
  code: string,
  state: string,
): Promise<ConnectOutcome> {
  const sentBefore = noteCallbackSent(state);
  const asked = connect(callback, code, state).then(
    (outcome): Answer => ({ outcome }),
    (cause: unknown): Answer => ({ cause }),
  );
  let until = Date.now() + GIVE_UP_MS;
  let lost: { cause: unknown } | null = null;
  let answer = await Promise.race([asked, pause(SLOW_ANSWER_MS)]);
  for (;;) {
    if (answer && 'outcome' in answer) return answer.outcome;
    if (answer && !lost) {
      const wait = mayStillSave(answer.cause, sentBefore);
      if (wait === null) throw answer.cause;
      lost = answer;
      until = Math.min(until, Date.now() + wait);
    }
    const saved = savedOutcome(callback, state);
    const seen = lost ? await saved : await Promise.race([saved, asked]);
    if (seen && 'kind' in seen) return seen;
    if (seen) {
      answer = seen;
      continue;
    }
    if (Date.now() >= until) break;
    answer = lost
      ? await pause(CHECK_EVERY_MS)
      : await Promise.race([asked, pause(CHECK_EVERY_MS)]);
  }
  throw lost ? lost.cause : new APIError('TIMEOUT_ERROR', 'The connection was not confirmed');
}

async function finish(callback: ConnectCallback): Promise<ConnectOutcome> {
  const { provider, code, state, setup } = callback;
  const name = provider === 'gitlab' ? 'GitLab' : 'GitHub';
  if (!code || !state) {
    // GitHub's install page may come back with neither.
    if (setup === 'request') return { kind: 'requested' };
    if (setup && (await isListed(callback))) return { kind: 'connected' };
    const key = code ? 'integrations.return.noState' : 'integrations.return.noCode';
    return { kind: 'failed', message: { key, vars: { name } } };
  }
  try {
    const outcome = await answerOrSaved(callback, code, state);
    markCallbackUsed(state);
    return outcome;
  } catch (cause: unknown) {
    return { kind: 'failed', message: failure(cause, 'integrations.return.failed') };
  }
}

const underWay = new Map<string, Promise<ConnectOutcome>>();

/**
 * Completes the connection a provider sent the owner back with, and always settles. The state works
 * once, so a page drawn again meanwhile waits for the same answer.
 */
export function finishConnection(callback: ConnectCallback): Promise<ConnectOutcome> {
  const key = callback.state ?? '';
  const started = underWay.get(key);
  if (started) return started;
  const finishing = finish(callback).finally(() => underWay.delete(key));
  underWay.set(key, finishing);
  return finishing;
}
