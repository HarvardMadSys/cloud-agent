import type { AgentJobApi } from '@/lib/api/agents';
import type { AttachedFile } from '../types';

/**
 * The files a turn's prompt carried, as its chips name them; none when it
 * carried none. A transcript page that left a turn's files out (an unusually
 * large record) gives none either, so its prompt shows no chips.
 */
export function attachedFiles(job: Pick<AgentJobApi, 'attachments'>): AttachedFile[] | undefined {
  const files = job.attachments ?? [];
  if (files.length === 0) return undefined;
  return files.map((file) => ({ path: file.path, sizeBytes: file.size_bytes }));
}
