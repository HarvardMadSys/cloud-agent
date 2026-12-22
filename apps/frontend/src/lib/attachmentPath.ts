// What may be written under /uploads, as `_repository_content_endpoint` in
// `cloud_agent/source_control/github_app.py` has it. The browser's check reports a bad path beside
// its file; the server's is the boundary.

const DRIVE_PREFIX = /^[A-Za-z]:[\\/]/;

/** Includes the line breaks that would split one file reference into several prompt lines. */
const CONTROL_CHARACTER = /[\u0000-\u001f\u007f]/;

export function isSafeUploadPath(path: string, maxLength: number): boolean {
  // Surrounding whitespace is part of a name; a path of only whitespace names nothing.
  if (!path.trim() || path.length > maxLength) return false;
  if (path.startsWith('/') || DRIVE_PREFIX.test(path)) return false;
  const parts = path.split('/');
  return parts.every(
    (part) =>
      part.length > 0 &&
      part !== '.' &&
      part !== '..' &&
      part.toLowerCase() !== '.git' &&
      !part.includes('\\') &&
      !CONTROL_CHARACTER.test(part),
  );
}

/**
 * `webkitRelativePath` is set for a directory upload only. Beyond a leading `./` the path is left
 * as given: rewriting an unsafe path would hide the problem.
 */
export function uploadPathFor(file: File): string {
  const relative = (file as File & { webkitRelativePath?: string }).webkitRelativePath;
  const raw = relative && relative.length > 0 ? relative : file.name;
  return raw.replace(/^(\.\/)+/, '');
}
