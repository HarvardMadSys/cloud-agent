import type { TranslationKey } from '@/lib/i18n/translate';
import { jsonRequest, requestJson } from './request';
import { worded } from '@/lib/utils/errors';

export interface PromptClarificationAnswer {
  question: string;
  answer: string;
}

interface RewritePromptRequest {
  prompt: string;
  model: string;
  model_connection_id: string;
  clarify: boolean;
  answers?: PromptClarificationAnswer[];
}

export type RewritePromptResult =
  | { kind: 'questions'; questions: string[] }
  | { kind: 'prompt'; prompt: string };

/**
 * The refusals said in the reader's language, by code. `rewrite_provider_failed` keeps the
 * service's words, which say what the provider did.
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

export async function rewritePrompt(
  body: RewritePromptRequest,
  signal?: AbortSignal,
): Promise<RewritePromptResult> {
  return requestJson<RewritePromptResult>(
    '/v1/agent/prompts/rewrite',
    jsonRequest('POST', body, signal),
  ).catch(worded(REFUSALS));
}
