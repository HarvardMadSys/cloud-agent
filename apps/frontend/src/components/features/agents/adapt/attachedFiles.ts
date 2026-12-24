import type { AgentJobApi } from '@/lib/api/agents';
import type { AttachedFile } from '../types';

/**
 * The files a turn's prompt carried; none too when a transcript page left them out of an unusually
 * large record.
 */
export function attachedFiles(
  job: Partial<Pick<AgentJobApi, 'attachments'>>,
): AttachedFile[] | undefined {
  const files = job.attachments ?? [];
  if (files.length === 0) return undefined;
  return files.map((file) => ({ path: file.path, sizeBytes: file.size_bytes }));
}
