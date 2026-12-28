import { forkAgentJob, type AgentForkApi } from '@/lib/api/agents';
import { accountSession } from '@/components/features/profile/accountResource';
import { offerComposerDraft } from '../composer/useComposerDraft';
import type { ForkKind } from './forkKinds';

interface PendingFork {
  answer: Promise<AgentForkApi>;
  draft?: string;
  /** The session of the latest asking. */
  session: number;
}

/** The Forks this page has asked for and has no answer to. */
const pending = new Map<string, PendingFork>();

/**
 * Make a Fork of the turn `anchorJobId`. Asked for again before its answer, by a reader who left
 * the task and came back, it is the same Fork.
 *
 * `draft`, Edit & rewind's message, waits in the new task's message box: the latest one asked with.
 * Not once its owner has signed out, which forgets the drafts in this browser.
 */
export function makeFork(
  kind: ForkKind,
  anchorJobId: string,
  userId: string | undefined,
  draft?: string,
): Promise<AgentForkApi> {
  const key = [kind, anchorJobId, userId].join();
  const known = pending.get(key);
  if (known) {
    known.draft = draft;
    known.session = accountSession();
    return known.answer;
  }
  const ask = () =>
    forkAgentJob(anchorJobId, {
      workspace: kind === 'join' ? 'shared' : 'own',
      rewind: kind === 'rewind',
    });
  const made = async () => {
    try {
      const fork = await ask().catch(async (cause: unknown) => {
        const lost = await import('./lostFork').catch(() => null);
        if (!lost) throw cause;
        return lost.askUntilAnswered(ask, cause);
      });
      if (request.draft !== undefined && userId && request.session === accountSession())
        offerComposerDraft(userId, fork.thread_id, request.draft);
      return fork;
    } finally {
      pending.delete(key);
    }
  };
  const request = { draft, session: accountSession() } as PendingFork;
  pending.set(key, request);
  request.answer = made();
  return request.answer;
}
