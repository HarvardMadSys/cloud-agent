/** The browser checks these for a prompt answer; the control plane's check is the boundary. */
export interface AttachmentLimits {
  max_files: number;
  max_file_bytes: number;
  max_total_bytes: number;
  max_path_length: number;
}

/** `1.8 MB`; a whole number keeps its shape, so the documented 5 MB does not read 5.0 MB. */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  const megabytes = bytes / (1024 * 1024);
  return `${Number.isInteger(megabytes) ? megabytes : megabytes.toFixed(1)} MB`;
}
