// Files from a drop, including whole folders: `DataTransfer.files` loses a dropped folder's
// contents and every relative path, so the tree is walked through `webkitGetAsEntry`.

interface FileSystemEntryLike {
  isFile: boolean;
  isDirectory: boolean;
  fullPath: string;
  file(onSuccess: (file: File) => void, onError: (error: unknown) => void): void;
  createReader(): {
    readEntries(
      onSuccess: (entries: FileSystemEntryLike[]) => void,
      onError: (error: unknown) => void,
    ): void;
  };
}

export const MAX_DROP_DEPTH = 16;
/** Files read of one drop. A prompt takes far fewer, and a project's folder can hold 50,000. */
export const MAX_DROP_FILES = 1_000;

interface DropSkipped {
  /** Files the browser could not read, and folders it could not list. */
  unreadable: number;
  /** Items more than `MAX_DROP_DEPTH` folders down. */
  tooDeep: number;
  /** Whether the drop went on after `MAX_DROP_FILES`. */
  tooMany: boolean;
}

export interface DroppedFiles {
  files: File[];
  skipped: DropSkipped;
}

function readFile(entry: FileSystemEntryLike): Promise<File | null> {
  return new Promise((resolve) => {
    entry.file(
      (file) => resolve(file),
      () => resolve(null),
    );
  });
}

/** `readEntries` returns a page of about a hundred and signals the end with an empty one. */
function readBatch(reader: ReturnType<FileSystemEntryLike['createReader']>) {
  return new Promise<FileSystemEntryLike[] | null>((resolve) => {
    reader.readEntries(
      (entries) => resolve(entries),
      () => resolve(null),
    );
  });
}

async function walk(entry: FileSystemEntryLike, depth: number, into: DroppedFiles): Promise<void> {
  // No path with a `.git` in it can be attached (`isSafeUploadPath`), and it holds thousands.
  if (entry.isDirectory && entry.fullPath.toLowerCase().endsWith('/.git')) return;
  if (depth > MAX_DROP_DEPTH) {
    into.skipped.tooDeep += 1;
    return;
  }
  if (into.files.length >= MAX_DROP_FILES) {
    into.skipped.tooMany = true;
    return;
  }
  if (entry.isFile) {
    const file = await readFile(entry);
    if (!file) {
      into.skipped.unreadable += 1;
      return;
    }
    // `fullPath` starts at the drop root with a slash; the folder picker reports none.
    const relative = entry.fullPath.replace(/^\/+/, '');
    Object.defineProperty(file, 'webkitRelativePath', { value: relative });
    into.files.push(file);
    return;
  }
  if (!entry.isDirectory) return;
  const reader = entry.createReader();
  for (;;) {
    const batch = await readBatch(reader);
    // What it listed before failing is kept; the folder counts as unread.
    if (batch === null) {
      into.skipped.unreadable += 1;
      return;
    }
    if (batch.length === 0) return;
    for (const child of batch) await walk(child, depth + 1, into);
    if (into.skipped.tooMany) return;
  }
}

/**
 * Every file a drop carries, with relative paths; what it leaves out is counted. Falls back to
 * `DataTransfer.files`, which loses folders, where `webkitGetAsEntry` is unavailable.
 */
export async function filesFromDataTransfer(transfer: DataTransfer): Promise<DroppedFiles> {
  const items = Array.from(transfer.items ?? []);
  const entries = items
    .filter((item) => item.kind === 'file')
    .map((item) =>
      typeof item.webkitGetAsEntry === 'function'
        ? (item.webkitGetAsEntry() as FileSystemEntryLike | null)
        : null,
    )
    .filter((entry): entry is FileSystemEntryLike => entry !== null);
  const dropped: DroppedFiles = {
    files: [],
    skipped: { unreadable: 0, tooDeep: 0, tooMany: false },
  };
  if (entries.length === 0) return { ...dropped, files: Array.from(transfer.files ?? []) };
  for (const entry of entries) await walk(entry, 0, dropped);
  return dropped;
}
