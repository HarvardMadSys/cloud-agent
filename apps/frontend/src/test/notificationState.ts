import type { AgentJobApi, AgentNotificationStateApi } from '@/lib/api/agents';

/** A running task, as the notification monitor reads it. */
export function watchedJob(overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return {
    id: 'job-1',
    thread_id: 'thread-1',
    title: 'Fix login',
    repo: 'owner/repo',
    state: 'running',
    current_attempt_id: 10,
    turn_no: 1,
    revision: 1,
    cancel_requested: false,
    finished_at: null,
    ...overrides,
  } as AgentJobApi;
}

/** One page of the monitor's read; `next_cursor` says that another follows. */
export function notificationPage(
  jobs: AgentJobApi[],
  next_cursor: string | null = null,
  overrides: Partial<AgentNotificationStateApi> = {},
): AgentNotificationStateApi {
  return {
    jobs: jobs.map((job) => ({
      id: job.id,
      thread_id: job.thread_id!,
      title: job.title || job.repo || 'Agent task',
      thread_revision: job.thread_revision ?? 0,
      repo: job.repo ?? null,
      state: job.state as AgentNotificationStateApi['jobs'][number]['state'],
      current_attempt_id: job.current_attempt_id,
      turn_no: job.turn_no ?? 1,
      revision: job.revision ?? 0,
      cancel_requested: job.cancel_requested,
      finished_at: job.finished_at ?? null,
      updated_at: job.updated_at ?? null,
    })),
    mode: 'snapshot',
    threads: [],
    deleted_job_ids: [],
    deleted_thread_ids: [],
    observed_at: new Date().toISOString(),
    next_cursor,
    change_cursor: next_cursor ? null : 'changes',
    reset_required: false,
    ...overrides,
  };
}
