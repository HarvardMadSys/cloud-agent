/** The browser checks these for a prompt answer; the control plane's check is the boundary. */
export interface AttachmentLimits {
  max_files: number;
  max_file_bytes: number;
  max_total_bytes: number;
  max_path_length: number;
}
