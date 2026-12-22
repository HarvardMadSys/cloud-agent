import { jsonRequest, requestJson } from './request';

interface AgentQuestionApi {
  id: string;
  header: string;
  question: string;
  multiple: boolean;
  options: { label: string; description: string }[];
  allow_custom: boolean;
  /** `plan_approval` renders the question as the plan's Markdown with feedback. */
  kind?: 'plan_approval' | null;
}

export interface AgentQuestionRequestApi {
  request_id: string;
  questions: AgentQuestionApi[];
}

/** The live turn that owns these requests, even when no question is waiting. */
export interface AgentQuestionsApi {
  questions: AgentQuestionRequestApi[];
  job_id: string | null;
  attempt_id: number | null;
}

interface AgentQuestionAnswerApi {
  request_id: string;
  job_id: string;
  attempt_id: number;
  answers: Record<string, string[]>;
  reject?: boolean;
}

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
