import type {
  AgentGitWorkspaceApi,
  AgentGitWorkspaceMetadataApi,
  AgentJobDirectoryApi,
  AgentJobFileApi,
  AgentJobFileEntryApi,
  AgentJobSymlinkApi,
} from '@/lib/api/agents';

/** What the server sends for each field of a workspace read that a test leaves out. */
const READ = {
  entries: null,
  content: null,
  size: null,
  binary: false,
  truncated: false,
  status: null,
  omitted_reason: null,
  writable: false,
  source: 'workspace',
} as const;

export function workspaceDirectory(
  fields: Partial<AgentJobDirectoryApi> = {},
): AgentJobDirectoryApi {
  return { ...READ, path: '', kind: 'directory', entries: [], ...fields };
}

export function workspaceFile(fields: Partial<AgentJobFileApi> = {}): AgentJobFileApi {
  return { ...READ, path: 'notes.txt', kind: 'file', ...fields };
}

export function workspaceSymlink(fields: Partial<AgentJobSymlinkApi> = {}): AgentJobSymlinkApi {
  return { ...READ, path: 'link', kind: 'symlink', ...fields };
}

/** A directory's child, named by the last part of its path. */
export function workspaceEntry(
  fields: Pick<AgentJobFileEntryApi, 'path'> & Partial<AgentJobFileEntryApi>,
): AgentJobFileEntryApi {
  return {
    name: fields.path.split('/').pop() ?? fields.path,
    kind: 'file',
    size: null,
    binary: false,
    truncated: false,
    status: null,
    omitted_reason: null,
    ...fields,
  };
}

/** A Git status read; `change_count` counts `changes` unless given. */
export function gitStatus(
  fields: Partial<AgentGitWorkspaceMetadataApi> = {},
): AgentGitWorkspaceMetadataApi {
  const changes = fields.changes ?? [];
  return {
    available: true,
    revision: null,
    branch: '',
    changes,
    change_count: changes.length,
    changes_omitted: false,
    too_large: false,
    ...fields,
  };
}

/** A full Git read; `change_count` counts `changes` unless given. */
export function gitView(fields: Partial<AgentGitWorkspaceApi> = {}): AgentGitWorkspaceApi {
  const changes = fields.changes ?? [];
  return {
    available: true,
    revision: null,
    branch: '',
    changes,
    change_count: changes.length,
    patch: '',
    commits: [],
    left_out: [],
    ...fields,
  };
}
