import { URI } from '@codingame/monaco-vscode-api/vscode/vs/base/common/uri';
import {
  FilePermission,
  FileSystemProviderErrorCode,
  FileType,
  toFileSystemProviderErrorCode,
  type IFileChange,
} from '@codingame/monaco-vscode-api/vscode/vs/platform/files/common/files';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { downloadAgentJobFile, getAgentJobFiles, writeAgentJobFile } from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';

import { WorkspaceFileSystem } from './workspaceFileSystem';

vi.mock('@/lib/api/agents');

const at = (path: string) =>
  URI.from({ scheme: 'cloud-agent', authority: 'ajob_1', path: `/workspace${path}` });
const text = (bytes: Uint8Array) => new TextDecoder().decode(bytes);
const code = (reading: Promise<unknown>) =>
  reading.then(
    () => null,
    (cause: Error) => toFileSystemProviderErrorCode(cause),
  );

function file(content: string | null, more: object = {}) {
  vi.mocked(getAgentJobFiles).mockResolvedValue({
    path: 'a.py',
    kind: 'file',
    content,
    size: content?.length ?? 0,
    writable: true,
    ...more,
  } as Awaited<ReturnType<typeof getAgentJobFiles>>);
}

describe('WorkspaceFileSystem', () => {
  let files: WorkspaceFileSystem;

  beforeEach(() => {
    vi.resetAllMocks();
    files = new WorkspaceFileSystem('ajob_1', 'Use the terminal', 'Text only');
  });

  it('lists a folder with what each entry is', async () => {
    vi.mocked(getAgentJobFiles).mockResolvedValue({
      path: 'src',
      kind: 'directory',
      entries: [
        { name: 'lib', path: 'src/lib', kind: 'directory' },
        { name: 'a.py', path: 'src/a.py', kind: 'file' },
        { name: 'link', path: 'src/link', kind: 'symlink' },
      ],
    } as Awaited<ReturnType<typeof getAgentJobFiles>>);

    expect(await files.readdir(at('/src'))).toEqual([
      ['lib', FileType.Directory],
      ['a.py', FileType.File],
      ['link', FileType.SymbolicLink],
    ]);
    expect(getAgentJobFiles).toHaveBeenCalledWith('ajob_1', 'src', true);
  });

  it('asks nothing for the workspace itself, for .git or outside the workspace', async () => {
    expect((await files.stat(at(''))).type).toBe(FileType.Directory);
    const { FileNotFound } = FileSystemProviderErrorCode;
    expect(await code(files.stat(at('/.git/HEAD')))).toBe(FileNotFound);
    expect(await code(files.readFile(at('s/passwd')))).toBe(FileNotFound);
    expect(getAgentJobFiles).not.toHaveBeenCalled();
  });

  it('keeps a file the same version until its content changes', async () => {
    file('one');
    const opened = await files.stat(at('/a.py'));
    expect(await files.stat(at('/a.py'))).toEqual(opened);

    file('two');
    const edited = await files.stat(at('/a.py'));
    expect(edited.mtime).toBeGreaterThan(opened.mtime);
    // VS Code lets a save through when only the time differs.
    expect(edited.size).not.toBe(opened.size);
    expect(Math.floor(edited.size)).toBe(opened.size);
  });

  it('takes what it saved for the version it has', async () => {
    file('one');
    await files.stat(at('/a.py'));
    vi.mocked(writeAgentJobFile).mockImplementation(async (_job, _path, content) => {
      file(content);
      return getAgentJobFiles('ajob_1', 'a.py');
    });
    await files.writeFile(at('/a.py'), new TextEncoder().encode('\ufeffmine é'));

    expect(writeAgentJobFile).toHaveBeenCalledWith('ajob_1', 'a.py', '\ufeffmine é');
    const saved = await files.stat(at('/a.py'));
    expect(await files.stat(at('/a.py'))).toEqual(saved);
    file('the agent’s');
    expect((await files.stat(at('/a.py'))).mtime).toBeGreaterThan(saved.mtime);
  });

  it('refuses to save what is not UTF-8 text', async () => {
    await expect(files.writeFile(at('/a.bin'), new Uint8Array([0xff, 0xfe]))).rejects.toThrow(
      'Text only',
    );
    expect(writeAgentJobFile).not.toHaveBeenCalled();
  });

  it('opens a file up to the size of a save as text that can be saved again', async () => {
    const long = 'x'.repeat(600 * 1024);
    vi.mocked(getAgentJobFiles).mockImplementation(async (_job, path, editing) => {
      const whole = editing
        ? { content: long, writable: true }
        : { content: null, writable: false };
      return { path, kind: 'file', size: long.length, ...whole } as Awaited<
        ReturnType<typeof getAgentJobFiles>
      >;
    });

    expect((await files.stat(at('/a.py'))).permissions).toBeUndefined();
    expect(text(await files.readFile(at('/a.py')))).toBe(long);
    expect(downloadAgentJobFile).not.toHaveBeenCalled();
  });

  it('opens a file too large to edit as read-only, from its download', async () => {
    file(null, { size: 900_000, writable: false, omitted_reason: 'too_large' });
    vi.mocked(downloadAgentJobFile).mockResolvedValue(new Blob(['long']));

    expect((await files.stat(at('/a.py'))).permissions).toBe(FilePermission.Readonly);
    expect(text(await files.readFile(at('/a.py')))).toBe('long');
  });

  it('says what the API refused, and what it cannot do', async () => {
    const { FileNotFound, NoPermissions, Unavailable } = FileSystemProviderErrorCode;
    for (const [status, expected] of [
      [404, FileNotFound],
      [403, NoPermissions],
      [409, Unavailable],
    ] as const) {
      vi.mocked(getAgentJobFiles).mockRejectedValue(new APIError('refused', 'Because', status));
      expect(await code(files.stat(at('/a.py')))).toBe(expected);
      await expect(files.stat(at('/a.py'))).rejects.toThrow('Because');
    }
    for (const operation of [files.mkdir(), files.delete(), files.rename()]) {
      await expect(operation).rejects.toThrow('Use the terminal');
    }
  });

  it('has the files it showed read again', async () => {
    file('one');
    await files.stat(at('/a.py'));
    const changes: IFileChange[] = [];
    files.onDidChangeFile((change) => changes.push(...change));
    files.refresh();
    expect(changes.map(({ resource }) => resource.toString())).toEqual([at('/a.py').toString()]);
  });
});
