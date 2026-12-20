import { config } from '@/config/env';
import { fetchWithAuth, jsonOrThrow } from './client';
import { expectOk } from './request';

/**
 * One agent whose sign-in this deployment keeps for the owner across their
 * chats: which agent and account, and since when. Never the sign-in itself,
 * which no route answers.
 */
export interface KeptSignIn {
  runtime: string;
  agent: string;
  /** The account the owner signs in to (ChatGPT, Grok, Meta). */
  account: string;
  /** When a chat last gave it, as an ISO 8601 time. */
  kept_at: string;
}

const PATH = '/v1/agent/subscription-logins';

/** The agents whose sign-in is kept for the owner, in agent order. */
export async function listKeptSignIns(signal?: AbortSignal): Promise<KeptSignIn[]> {
  const body = await jsonOrThrow<{ kept: KeptSignIn[] }>(
    await fetchWithAuth(config.apiBase, PATH, { signal }),
  );
  return body.kept;
}

/**
 * Forget the owner's kept sign-in to `runtime`: it is deleted, and each chat
 * that still holds it drops it when its agent next starts.
 */
export async function forgetKeptSignIn(runtime: string): Promise<void> {
  const response = await fetchWithAuth(config.apiBase, `${PATH}/${encodeURIComponent(runtime)}`, {
    method: 'DELETE',
  });
  await expectOk(response);
}
