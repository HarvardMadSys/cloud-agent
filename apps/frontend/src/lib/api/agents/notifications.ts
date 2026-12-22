import { requestJson, withQuery } from '../request';

export interface AgentNotificationJobApi {
  id: string;
  thread_id: string;
  title: string;
  thread_revision: number;
  repo: string | null;
  state: 'queued' | 'waiting' | 'running' | 'succeeded' | 'failed' | 'cancelled';
  current_attempt_id: number | null;
  turn_no: number;
  revision: number;
  cancel_requested: boolean;
  finished_at: string | null;
  updated_at: string | null;
}

export interface AgentNotificationThreadApi {
  id: string;
  title: string;
  revision: number;
}

export interface AgentNotificationStateApi {
  jobs: AgentNotificationJobApi[];
  threads: AgentNotificationThreadApi[];
  deleted_job_ids: string[];
  deleted_thread_ids: string[];
  observed_at: string;
  next_cursor: string | null;
  change_cursor: string | null;
  reset_required: boolean;
}

export async function getAgentNotificationState(
  cursor?: string,
): Promise<AgentNotificationStateApi> {
  return requestJson(withQuery('/v1/agent/notifications/state', { limit: 200, cursor }));
}
