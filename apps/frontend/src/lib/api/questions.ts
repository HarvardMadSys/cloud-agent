import type { ApiSchemas } from './generated';
import { jsonRequest, requestJson } from './request';
import type { Sent } from './sent';

/** A question of `kind` `plan_approval` renders as the plan's Markdown with feedback. */
export type AgentQuestionRequestApi = Sent<ApiSchemas['AgentQuestionRequest']>;

/** The live turn that owns these requests, even when no question is waiting. */
export type AgentQuestionsApi = Sent<ApiSchemas['AgentThreadQuestionsResponse']>;

type AgentQuestionAnswerApi = ApiSchemas['AgentQuestionAnswer'];

function questionsPath(threadId: string): string {
  return `/v1/agent/threads/${encodeURIComponent(threadId)}/questions`;
}

export async function listThreadQuestions(
  threadId: string,
  signal?: AbortSignal,
): Promise<AgentQuestionsApi> {
  return requestJson(questionsPath(threadId), { signal });
}

export async function answerThreadQuestion(
  threadId: string,
  answer: AgentQuestionAnswerApi,
): Promise<{ accepted: boolean }> {
  return requestJson(questionsPath(threadId), jsonRequest('POST', answer));
}
