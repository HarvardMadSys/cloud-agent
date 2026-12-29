import { vi } from 'vitest';
import {
  getAgentJob,
  getAgentJobThread,
  listAllAgentThreadEvents,
  type AgentJobApi,
} from '@/lib/api/agents';
import { JobDetail } from '@/components/features/agents/job-detail/JobDetail';
import { useAgentJob } from '@/components/features/agents/useAgentJob';
import { threadFields } from './agentJobs';

// Import this after `jobDetailPage`, whose API it answers for.

/** The API answers with the conversation of `jobs`, read as they are by then. */
export function answerConversation(jobs: AgentJobApi[]): void {
  vi.mocked(getAgentJob).mockImplementation(async (id) => jobs.find((job) => job.id === id)!);
  vi.mocked(getAgentJobThread).mockImplementation(async () => ({
    ...threadFields(jobs[0]!.thread_id),
    jobs: [...jobs],
    messages: [],
    current_job_id: jobs.at(-1)!.id,
  }));
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
}

/** A task page that reads its conversation itself, as the route draws it. */
export function ReadTaskPage({
  jobId,
  onNewerTurn,
}: {
  jobId: string;
  onNewerTurn: (jobId: string) => void;
}) {
  const { job, events, threadJobs, reload } = useAgentJob(jobId, { onNewerTurn });
  if (!job) return null;
  return (
    <JobDetail userId="alice" job={job} events={events} threadJobs={threadJobs} onReload={reload} />
  );
}
