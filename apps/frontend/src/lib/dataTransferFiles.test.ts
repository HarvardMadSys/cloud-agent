// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import { filesFromDataTransfer } from './dataTransferFiles';

/** A `FileSystemEntry` for one file, as the browser hands it to a drop. */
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

/** An entry the browser cannot read: a file it lost access to, or a folder it cannot list. */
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

const NOTHING_SKIPPED = { unreadable: 0, tooDeep: 0 };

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
    // readEntries returns a page at a time; stopping at the first would
    // silently drop everything past roughly a hundred files.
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
      skipped: { unreadable: 0, tooDeep: 1 },
    });
  });

  it('follows a tree exactly as deep as the cap, and counts each item past it', async () => {
    // d0 is the dropped folder, so kept.txt in d15 is inside 16 folders and is
    // followed; what d16 holds is inside 17 and is not.
    const d16 = directoryEntry('/d16', [[fileEntry('/d16/lost.txt'), fileEntry('/d16/too.txt')]]);
    let entry = directoryEntry('/d15', [[fileEntry('/d15/kept.txt'), d16]]);
    for (let depth = 14; depth >= 0; depth -= 1) {
      entry = directoryEntry(`/d${depth}`, [[entry]]);
    }
    const found = await filesFromDataTransfer(transfer([entry]));
    expect(found.files.map((file) => file.name)).toEqual(['kept.txt']);
    expect(found.skipped).toEqual({ unreadable: 0, tooDeep: 2 });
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
    expect(found.skipped).toEqual({ unreadable: 3, tooDeep: 0 });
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
    expect(found.skipped).toEqual({ unreadable: 1, tooDeep: 0 });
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
