// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import { filesFromDataTransfer } from './dataTransferFiles';

function fileEntry(fullPath: string, body = 'x') {
  const name = fullPath.split('/').pop()!;
  return {
    isFile: true,
    isDirectory: false,
    fullPath,
    file: (ok: (file: File) => void) => ok(new File([body], name)),
    createReader: () => ({ readEntries: (ok: (e: never[]) => void) => ok([]) }),
  };
}

/** A directory entry whose reader pages, the way real ones do. */
function directoryEntry(fullPath: string, pages: unknown[][]) {
  let at = 0;
  return {
    isFile: false,
    isDirectory: true,
    fullPath,
    file: () => {},
    createReader: () => ({
      readEntries: (ok: (entries: unknown[]) => void) => ok(at < pages.length ? pages[at++]! : []),
    }),
  };
}

function unreadableEntry(fullPath: string, isFile: boolean) {
  const refuse = (_ok: unknown, fail: (error: unknown) => void) =>
    fail(new DOMException('A requested file or directory could not be found.', 'NotFoundError'));
  return {
    isFile,
    isDirectory: !isFile,
    fullPath,
    file: refuse,
    createReader: () => ({ readEntries: refuse }),
  };
}

const NOTHING_SKIPPED = { unreadable: 0, tooDeep: 0, tooMany: false };

function transfer(entries: unknown[], files: File[] = []): DataTransfer {
  return {
    items: entries.map((entry) => ({ kind: 'file', webkitGetAsEntry: () => entry })),
    files,
  } as unknown as DataTransfer;
}

describe('filesFromDataTransfer', () => {
  it('reads a plain dropped file', async () => {
    const found = await filesFromDataTransfer(transfer([fileEntry('/notes.md')]));
    expect(found.files.map((file) => file.name)).toEqual(['notes.md']);
    expect(found.skipped).toEqual(NOTHING_SKIPPED);
  });

  it('gives each file the relative path the folder picker would have', async () => {
    const found = await filesFromDataTransfer(
      transfer([
        directoryEntry('/specs', [
          [
            fileEntry('/specs/api.md'),
            directoryEntry('/specs/diagrams', [[fileEntry('/specs/diagrams/flow.svg')]]),
          ],
        ]),
      ]),
    );
    expect(
      found.files.map((file) => (file as File & { webkitRelativePath: string }).webkitRelativePath),
    ).toEqual(['specs/api.md', 'specs/diagrams/flow.svg']);
  });

  it('keeps reading a directory until its reader is empty', async () => {
    const found = await filesFromDataTransfer(
      transfer([
        directoryEntry('/big', [
          [fileEntry('/big/1.txt')],
          [fileEntry('/big/2.txt')],
          [fileEntry('/big/3.txt')],
        ]),
      ]),
    );
    expect(found.files.map((file) => file.name)).toEqual(['1.txt', '2.txt', '3.txt']);
  });

  it('stops following a pathologically deep tree, and counts what it left out', async () => {
    let entry: ReturnType<typeof directoryEntry> = directoryEntry('/d20', [
      [fileEntry('/d20/deep.txt')],
    ]);
    for (let depth = 19; depth >= 0; depth -= 1) {
      entry = directoryEntry(`/d${depth}`, [[entry]]);
    }
    expect(await filesFromDataTransfer(transfer([entry]))).toEqual({
      files: [],
      skipped: { ...NOTHING_SKIPPED, tooDeep: 1 },
    });
  });

  it('follows a tree exactly as deep as the cap, and counts each item past it', async () => {
    // d15 is inside 16 folders and is followed; what d16 holds is inside 17 and is not.
    const d16 = directoryEntry('/d16', [[fileEntry('/d16/lost.txt'), fileEntry('/d16/too.txt')]]);
    let entry = directoryEntry('/d15', [[fileEntry('/d15/kept.txt'), d16]]);
    for (let depth = 14; depth >= 0; depth -= 1) {
      entry = directoryEntry(`/d${depth}`, [[entry]]);
    }
    const found = await filesFromDataTransfer(transfer([entry]));
    expect(found.files.map((file) => file.name)).toEqual(['kept.txt']);
    expect(found.skipped).toEqual({ ...NOTHING_SKIPPED, tooDeep: 2 });
  });

  it('opens no more files than a drop may hold, and none of the repository itself', async () => {
    let opened = 0;
    const files = Array.from({ length: 1_200 }, (_, at) => {
      const entry = fileEntry(`/app/${at}.ts`);
      return { ...entry, file: (ok: (file: File) => void) => (opened++, entry.file(ok)) };
    });
    const git = directoryEntry('/app/.git', [[unreadableEntry('/app/.git/HEAD', true)]]);
    const found = await filesFromDataTransfer(transfer([directoryEntry('/app', [[git], files])]));
    expect(found.files).toHaveLength(1_000);
    expect(opened).toBe(1_000);
    expect(found.skipped).toEqual({ ...NOTHING_SKIPPED, tooMany: true });
  });

  it('misses nothing when only the repository itself follows the last file it may read', async () => {
    const files = Array.from({ length: 1_000 }, (_, at) => fileEntry(`/app/${at}.ts`));
    const git = directoryEntry('/app/.Git', [[fileEntry('/app/.Git/HEAD')]]);
    const found = await filesFromDataTransfer(transfer([directoryEntry('/app', [files, [git]])]));
    expect(found.files).toHaveLength(1_000);
    expect(found.skipped).toEqual(NOTHING_SKIPPED);
  });

  it('keeps what it can read and counts each file or folder it cannot', async () => {
    const found = await filesFromDataTransfer(
      transfer([
        fileEntry('/notes.md'),
        unreadableEntry('/moved.md', true),
        directoryEntry('/specs', [
          [
            fileEntry('/specs/api.md'),
            unreadableEntry('/specs/locked.md', true),
            unreadableEntry('/specs/private', false),
          ],
        ]),
      ]),
    );
    expect(found.files.map((file) => file.name)).toEqual(['notes.md', 'api.md']);
    expect(found.skipped).toEqual({ ...NOTHING_SKIPPED, unreadable: 3 });
  });

  it('keeps the part of a folder it listed before the browser failed to list the rest', async () => {
    let page = 0;
    const failing = {
      ...directoryEntry('/big', []),
      createReader: () => ({
        readEntries: (ok: (entries: unknown[]) => void, fail: (error: unknown) => void) =>
          page++ === 0 ? ok([fileEntry('/big/1.txt')]) : fail(new Error('listing failed')),
      }),
    };
    const found = await filesFromDataTransfer(transfer([failing]));
    expect(found.files.map((file) => file.name)).toEqual(['1.txt']);
    expect(found.skipped).toEqual({ ...NOTHING_SKIPPED, unreadable: 1 });
  });

  it('falls back to the flat file list where entries are unavailable', async () => {
    const plain = new File(['x'], 'legacy.txt');
    const dropped = {
      items: [{ kind: 'file' }],
      files: [plain],
    } as unknown as DataTransfer;
    expect(await filesFromDataTransfer(dropped)).toEqual({
      files: [plain],
      skipped: NOTHING_SKIPPED,
    });
  });
});
