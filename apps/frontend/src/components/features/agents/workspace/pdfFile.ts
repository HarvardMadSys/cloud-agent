import {
  downloadAgentJobFile,
  FILE_DOWNLOAD_MAX_BYTES,
  type AgentJobFileApi,
} from '@/lib/api/agents';

/** Past the preview limit, but small enough for the download route. */
export function isDownloadable(file: AgentJobFileApi): boolean {
  return (
    file.truncated &&
    file.content == null &&
    file.status !== 'deleted' &&
    file.size != null &&
    file.size <= FILE_DOWNLOAD_MAX_BYTES
  );
}

/** By its name, and by its first bytes where they are here. */
export function isPdf(file: AgentJobFileApi): boolean {
  if (!/\.pdf$/i.test(file.path)) return false;
  // `%PDF-`, and the same in base64. A PDF without binary parts arrives as text.
  return (
    isDownloadable(file) ||
    Boolean(file.content_base64?.startsWith('JVBERi')) ||
    Boolean(file.content?.startsWith('%PDF-'))
  );
}

export async function readPdf(jobId: string, file: AgentJobFileApi): Promise<Uint8Array> {
  if (file.content_base64 != null)
    return Uint8Array.from(atob(file.content_base64), (char) => char.charCodeAt(0));
  if (file.content != null) return new TextEncoder().encode(file.content);
  return new Uint8Array(await (await downloadAgentJobFile(jobId, file.path)).arrayBuffer());
}
