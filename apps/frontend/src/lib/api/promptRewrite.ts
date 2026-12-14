import { config } from '@/config/env';
import type { TranslationKey } from '@/lib/i18n/translate';
import { worded } from '@/lib/utils/errors';
import { fetchWithAuth, jsonOrThrow } from './client';

export interface PromptClarificationAnswer {
  question: string;
  answer: string;
}

export interface RewritePromptRequest {
  prompt: string;
  /** The model the composer has selected, and the connection it is on. */
  model: string;
  model_connection_id: string;
  clarify: boolean;
  answers?: PromptClarificationAnswer[];
}

export type RewritePromptResult =
  | { kind: 'questions'; questions: string[] }
  | { kind: 'prompt'; prompt: string };

/**
 * The service's refusals of a rewrite, said in the reader's language: each of
 * these codes has one sentence (`application/prompt_rewrite.py`).
 * `rewrite_provider_failed` is not here: its sentence says what the provider
 * did, which its code does not, so it keeps the service's words.
 */
const REFUSALS: Readonly<Record<string, TranslationKey>> = {
  rewrite_in_progress: 'rewrite.refused.running',
  rewrite_limit: 'rewrite.refused.limit',
  rewrite_rate_limited: 'rewrite.refused.quota',
  rewrite_unavailable: 'rewrite.refused.unavailable',
  model_not_available: 'rewrite.refused.model',
  model_starting: 'rewrite.refused.starting',
  invalid_rewrite: 'rewrite.refused.incomplete',
  invalid_rewrite_request: 'rewrite.refused.request',
};

/** Improve a draft without creating a job or sending a conversation message. */
export async function rewritePrompt(
  body: RewritePromptRequest,
  signal?: AbortSignal,
): Promise<RewritePromptResult> {
  const response = await fetchWithAuth(config.apiBase, '/v1/agent/prompts/rewrite', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  });
  return jsonOrThrow<RewritePromptResult>(response).catch(worded(REFUSALS));
}
