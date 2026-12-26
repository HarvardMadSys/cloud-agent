import type { AgentJobApi } from '@/lib/api/agents';
import { promptTitle } from '@/lib/cutText';
import { projectKey } from '@/lib/temporaryWorkspace';
import { recordedResultUrl } from '../recordedResultUrl';
import type { AgentJob } from '../types';
import { attachedFiles } from './attachedFiles';
import {
  failureCauseOf,
  ownerFailureMessage,
  storedGoalTurn,
  toDisplayGoal,
  toDisplayState,
} from './jobState';
import { toTurnResources } from './resources';

function projectFields(
  job: AgentJobApi,
): Partial<Pick<AgentJob, 'projectId' | 'projectName' | 'repositories' | 'workspacePullRequests'>> {
  const out: Partial<
    Pick<AgentJob, 'projectId' | 'projectName' | 'repositories' | 'workspacePullRequests'>
  > = {};
  if (job.project_id) out.projectId = job.project_id;
  if (job.project_name) out.projectName = job.project_name;
  if (job.repositories?.length) {
    out.repositories = job.repositories.map((item) => ({
      repo: item.repo,
      mountPath: item.mount_path,
      baseSha: item.base_sha,
      ordinal: item.ordinal,
    }));
  }
  if (job.workspace_pull_requests?.length) {
    out.workspacePullRequests = job.workspace_pull_requests.map((pr) => ({
      repo: pr.repo,
      number: pr.number,
      url: pr.url,
      headRef: pr.head_ref,
      baseRef: pr.base_ref,
      draft: pr.draft,
    }));
  }
  return out;
}

/** What the reader asked for, and with what. */
function request(job: AgentJobApi) {
  const attachments = attachedFiles(job);
  const goalTurn = storedGoalTurn(job);
  return {
    title: job.title ?? promptTitle(job.task_prompt),
    prompt: job.task_prompt,
    ...(attachments ? { attachmentCount: attachments.length, attachments } : {}),
    repo: projectKey(job.repo, job.project_id),
    ...projectFields(job),
    baseRef: job.base_ref ?? undefined,
    baseSha: (job.base_sha ?? '').slice(0, 7),
    branch: job.output_branch ?? '',
    runtime: job.runtime,
    model: job.model,
    ...(job.model_connection_id ? { modelConnectionId: job.model_connection_id } : {}),
    reasoningEffort: job.reasoning_effort ?? undefined,
    skills: job.skills ?? [],
    ...(job.goal ? { goal: toDisplayGoal(job.goal) } : {}),
    ...(goalTurn ? { goalTurn } : {}),
  };
}

/** The sandbox and the agent's own session behind the run, and what can be made of them. */
function session(job: AgentJobApi) {
  return {
    ...(job.context_status ? { contextStatus: job.context_status } : {}),
    ...(job.resident_state ? { residentState: job.resident_state } : {}),
    ...(job.sandbox_id ? { sandboxId: job.sandbox_id } : {}),
    ...(job.workspace_shared ? { workspaceShared: true } : {}),
    ...(job.native_state ? { nativeState: job.native_state } : {}),
    ...(job.native_fork_available ? { nativeForkAvailable: true } : {}),
    ...(job.native_fork_unavailable ? { nativeForkUnavailable: job.native_fork_unavailable } : {}),
    ...(job.fork_anchor_job_id ? { forkSourceJobId: job.fork_anchor_job_id } : {}),
  };
}

/**
 * What the job's own record says, with no log and no conversation read: all that a list shows. The
 * task list ships with every page, so nothing here may import the transcript's code; `jobAdapter`
 * adds what the log and the conversation say.
 */
export function recordedJob(job: AgentJobApi): AgentJob {
  const failureCause = failureCauseOf(job.detail);
  const workspacePrUrl = recordedResultUrl(job.workspace_pr_url);

  return {
    id: job.id,
    createdAt: job.created_at,
    startedAt: job.started_at,
    finishedAt: job.finished_at,
    currentAttemptId: job.current_attempt_id,
    pinnedAt: job.pinned_at,
    archivedAt: job.archived_at,
    ...request(job),
    state: toDisplayState(job),
    cancelRequested: job.cancel_requested,
    conversationState: job.conversation_state,
    ...(job.waiting_for_sign_in ? { signInWait: true } : {}),
    stateNote: job.detail ? ownerFailureMessage(job.detail) : undefined,
    ...(failureCause ? { failureCause } : {}),
    ...(job.thread_preview ? { threadPreview: true } : {}),
    ...session(job),
    ...(workspacePrUrl ? { workspacePrUrl } : {}),
    ...(typeof job.duration_ms === 'number' ? { durationMs: job.duration_ms } : {}),
    ...(job.resources ? { resources: toTurnResources(job.resources) } : {}),
    attempts: [],
    events: [],
    diffFiles: [],
    threadId: job.thread_id,
    turnNo: job.turn_no,
    threadMessages: [],
    historyIncludesPrompt: false,
    prUrl: recordedResultUrl(job.published_pr_url),
  };
}
