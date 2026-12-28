// Loaded before the web server (`Dockerfile.web`). A page that was open when the server was
// updated goes on asking for the script files of its own release, and this keeps them there.
//
// The volume holds the files of the releases that ran last. Next.js reads the list of its static
// files once, when it starts, so the earlier ones are linked beside this release's own first. Their
// names contain a hash of their content: files of several releases stand side by side.
//
// Nothing here may keep the server from starting: this release's own files are in the image.
import {
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  renameSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

/** How long after a release was replaced its files stay, and of how many releases at most. */
export const KEPT_DAYS = 7;
export const KEPT_RELEASES = 30;

function entries(folder) {
  if (!existsSync(folder)) return [];
  return readdirSync(folder, { recursive: true, withFileTypes: true }).map((entry) => ({
    entry,
    path: relative(folder, join(entry.parentPath, entry.name)),
  }));
}

function filesIn(folder) {
  return entries(folder).flatMap(({ entry, path }) => (entry.isFile() ? [path] : []));
}

function writeWhole(path, write) {
  mkdirSync(dirname(path), { recursive: true });
  write(`${path}.new`);
  renameSync(`${path}.new`, path);
}

function readReleases(list) {
  try {
    const releases = JSON.parse(readFileSync(list, 'utf8'));
    return releases.filter(
      (past) =>
        typeof past?.id === 'string' &&
        Array.isArray(past.files) &&
        past.files.every((path) => typeof path === 'string'),
    );
  } catch {
    // The first start, or a list that is none: the files are then collected anew.
    return [];
  }
}

/**
 * `release` is the build's own name, `served` the folder Next.js serves, `kept` the volume. Returns
 * how many earlier releases are kept.
 */
export function keepReleaseFiles({ release, served, kept, now = Date.now() }) {
  const list = join(kept, 'releases.json');
  const stored = join(kept, 'files');
  // A container that starts again still has the links of its last start.
  for (const { entry, path } of entries(served)) {
    if (entry.isSymbolicLink()) rmSync(join(served, path));
  }
  const own = filesIn(served);
  const earlier = readReleases(list)
    .filter(({ id }) => id !== release)
    .map((past) => ({ ...past, replaced: past.replaced ?? now }))
    .filter(({ replaced }) => now - replaced < KEPT_DAYS * 86_400_000)
    .slice(-KEPT_RELEASES);
  const needed = new Set(earlier.flatMap(({ files }) => files));
  for (const path of needed) {
    const link = join(served, path);
    if (existsSync(link) || !existsSync(join(stored, path))) continue;
    mkdirSync(dirname(link), { recursive: true });
    symlinkSync(join(stored, path), link);
  }

  // Dropped files go before new ones come, so that a full disk frees itself.
  for (const path of own) needed.add(path);
  for (const path of filesIn(stored)) if (!needed.has(path)) rmSync(join(stored, path));
  writeWhole(list, (path) =>
    writeFileSync(path, JSON.stringify([...earlier, { id: release, files: own }])),
  );
  for (const path of own) {
    if (existsSync(join(stored, path))) continue;
    writeWhole(join(stored, path), (copy) => cpSync(join(served, path), copy));
  }
  return earlier.length;
}

// Beside the server in the image; anywhere else it only exports.
const APP = dirname(fileURLToPath(import.meta.url));
const BUILD_ID = join(APP, '.next/BUILD_ID');
if (existsSync(BUILD_ID)) {
  try {
    const releases = keepReleaseFiles({
      release: readFileSync(BUILD_ID, 'utf8').trim(),
      served: join(APP, '.next/static'),
      kept: join(APP, 'kept-releases'),
    });
    console.log(`Kept the files of ${releases} earlier releases for pages that are open`);
  } catch (error) {
    console.error(`Could not keep all files of earlier releases: ${error.message}`);
  }
}
