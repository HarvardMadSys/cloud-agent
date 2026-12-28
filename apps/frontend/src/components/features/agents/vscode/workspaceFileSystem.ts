import { Emitter, Event } from '@codingame/monaco-vscode-api/vscode/vs/base/common/event';
import { Disposable } from '@codingame/monaco-vscode-api/vscode/vs/base/common/lifecycle';
import { URI } from '@codingame/monaco-vscode-api/vscode/vs/base/common/uri';
import {
  createFileSystemProviderError,
  FileChangeType,
  FilePermission,
  FileSystemProviderCapabilities,
  FileSystemProviderErrorCode,
  FileType,
  type IFileChange,
  type IFileSystemProviderWithFileReadWriteCapability,
  type IStat,
} from '@codingame/monaco-vscode-api/vscode/vs/platform/files/common/files';

import {
  downloadAgentJobFile,
  getAgentJobFiles,
  writeAgentJobFile,
  type AgentJobFilesApi,
} from '@/lib/api/agents';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

/** Not `file`: the library puts a file system in the page's memory under that one. */
export const WORKSPACE_SCHEME = 'cloud-agent';
/** Where the sandbox has the workspace, so that paths read as they do in its terminals. */
export const WORKSPACE_ROOT = '/workspace';

const TYPES = {
  file: FileType.File,
  directory: FileType.Directory,
  symlink: FileType.SymbolicLink,
} as const;

interface Version {
  content: string;
  size: number;
  mtime: number;
  changes: number;
}

function refused(cause: unknown): Error {
  const status = cause instanceof APIError ? cause.statusCode : undefined;
  const code =
    status === 404
      ? FileSystemProviderErrorCode.FileNotFound
      : status === 403
        ? FileSystemProviderErrorCode.NoPermissions
        : FileSystemProviderErrorCode.Unavailable;
  return createFileSystemProviderError(getErrorMessage(cause), code);
}

/** The API's path of a file, `''` for the workspace itself. It serves nothing of `.git`. */
function relativePath(resource: URI): string {
  const path = resource.path.slice(WORKSPACE_ROOT.length + 1);
  const inside = resource.path === WORKSPACE_ROOT || resource.path.startsWith(`${WORKSPACE_ROOT}/`);
  if (!inside || path.split('/').some((part) => part.toLowerCase() === '.git')) {
    throw createFileSystemProviderError(resource.path, FileSystemProviderErrorCode.FileNotFound);
  }
  return path;
}

function base64Bytes(encoded: string): Uint8Array {
  return Uint8Array.from(atob(encoded), (character) => character.charCodeAt(0));
}

/**
 * A chat's workspace as VS Code's file system, through the API that the Files tab reads.
 *
 * The API gives no modification time, so a file's is when this page first saw its content. VS Code
 * refuses to save over a file that is newer than what it opened, and then offers to compare.
 */
export class WorkspaceFileSystem
  extends Disposable
  implements IFileSystemProviderWithFileReadWriteCapability
{
  readonly capabilities =
    FileSystemProviderCapabilities.FileReadWrite | FileSystemProviderCapabilities.PathCaseSensitive;
  readonly onDidChangeCapabilities = Event.None;
  private readonly changed = this._register(new Emitter<readonly IFileChange[]>());
  readonly onDidChangeFile = this.changed.event;
  private readonly versions = new Map<string, Version>();
  /** Each chat's is its own to VS Code, which keeps what an extension stores for a workspace. */
  readonly root: URI;

  constructor(
    private readonly jobId: string,
    private readonly unsupported: string,
    private readonly textOnly: string,
  ) {
    super();
    this.root = URI.from({ scheme: WORKSPACE_SCHEME, authority: jobId, path: WORKSPACE_ROOT });
  }

  /** Has VS Code read again the files it has open. */
  refresh(): void {
    this.changed.fire(
      Array.from(this.versions.keys(), (path) => ({
        type: FileChangeType.UPDATED,
        resource: this.root.with({ path: `${WORKSPACE_ROOT}/${path}` }),
      })),
    );
  }

  watch() {
    return Disposable.None;
  }

  async stat(resource: URI): Promise<IStat> {
    const path = relativePath(resource);
    if (!path) return { type: FileType.Directory, ctime: 0, mtime: 0, size: 0 };
    const node = await this.look(path);
    if (node.kind !== 'file') return { type: TYPES[node.kind], ctime: 0, mtime: 0, size: 0 };
    const { size, mtime, changes } = this.seen(
      path,
      node.content ?? node.content_base64 ?? `${node.size}`,
      node.size ?? 0,
    );
    return {
      type: FileType.File,
      ctime: 0,
      mtime,
      // VS Code takes a newer file of the same size for the same file. The fraction tells the two
      // apart, and is too small to show.
      size: size + changes / 2 ** 20,
      ...(node.writable ? {} : { permissions: FilePermission.Readonly }),
    };
  }

  async readdir(resource: URI): Promise<[string, FileType][]> {
    const node = await this.look(relativePath(resource));
    if (node.kind !== 'directory') {
      throw createFileSystemProviderError(
        resource.path,
        FileSystemProviderErrorCode.FileNotADirectory,
      );
    }
    return (node.entries ?? []).map(({ name, kind }) => [name, TYPES[kind]]);
  }

  async readFile(resource: URI): Promise<Uint8Array> {
    const path = relativePath(resource);
    const node = await this.look(path);
    if (node.kind === 'file' && typeof node.content === 'string') {
      return new TextEncoder().encode(node.content);
    }
    if (node.kind === 'file' && node.content_base64) return base64Bytes(node.content_base64);
    try {
      // Larger than a save accepts.
      return new Uint8Array(await (await downloadAgentJobFile(this.jobId, path)).arrayBuffer());
    } catch (cause) {
      throw refused(cause);
    }
  }

  async writeFile(resource: URI, bytes: Uint8Array): Promise<void> {
    const path = relativePath(resource);
    let content: string;
    try {
      content = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
    } catch {
      throw createFileSystemProviderError(this.textOnly, FileSystemProviderErrorCode.NoPermissions);
    }
    try {
      await writeAgentJobFile(this.jobId, path, content);
    } catch (cause) {
      throw refused(cause);
    }
    this.seen(path, content, bytes.length);
  }

  // The API has none of these. The terminal does them.
  async mkdir(): Promise<void> {
    throw this.notHere();
  }

  async delete(): Promise<void> {
    throw this.notHere();
  }

  async rename(): Promise<void> {
    throw this.notHere();
  }

  private notHere(): Error {
    return createFileSystemProviderError(
      this.unsupported,
      FileSystemProviderErrorCode.NoPermissions,
    );
  }

  private async look(path: string): Promise<AgentJobFilesApi> {
    try {
      return await getAgentJobFiles(this.jobId, path, true);
    } catch (cause) {
      throw refused(cause);
    }
  }

  private seen(path: string, content: string, size: number): Version {
    const last = this.versions.get(path);
    if (last?.content === content) return last;
    const next = {
      content,
      size,
      mtime: Math.max(Date.now(), (last?.mtime ?? 0) + 1),
      changes: last ? last.changes + 1 : 0,
    };
    this.versions.set(path, next);
    return next;
  }
}
