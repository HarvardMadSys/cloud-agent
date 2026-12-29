// `npm run look:compare -- <before> <after> [--allow <change>]...`: what differs between two
// folders that `npm run look` wrote. It exits with 1 when something does that is not allowed.
import { spawnSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync, realpathSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

/** `npm run look` writes it to the folder when every screen has been opened. */
export const FINISHED = 'finished';

const ATTRIBUTE = / ([^\s=]+)=("(?:[^"\\]|\\.)*")/g;

/** `<button class="a b">` as its tag and its attributes; undefined for a line of text. */
function element(line) {
  const tag = /^ *<([^\s>]+)/.exec(line)?.[1];
  return (
    tag && { tag, attributes: new Map([...line.matchAll(ATTRIBUTE)].map((m) => [m[1], m[2]])) }
  );
}

/** How deep in the page a line is: the elements around it. */
const depth = (line) => line.search(/\S/);

/** What became of an element between two lines, one text for each change. */
function changesOf(before, after) {
  const [a, b] = [element(before), element(after)];
  const same = a && b ? a.tag === b.tag : before.trim() === after.trim();
  if (!same) return [`${before.trim()} became ${after.trim()}`];
  const further = depth(after) - depth(before);
  const moved = `${a ? `<${a.tag}>` : after.trim()} moved ${Math.abs(further)} ${further > 0 ? 'in' : 'out'}`;
  return [...(further ? [moved] : []), ...(a ? attributeChanges(a, b) : [])];
}

function attributeChanges(a, b) {
  const names = new Set([...a.attributes.keys(), ...b.attributes.keys()]);
  return [...names].flatMap((name) => {
    const [was, is] = [a.attributes.get(name), b.attributes.get(name)];
    if (was === is) return [];
    if (name !== 'class' || !was || !is) {
      if (was === undefined) return [`${name}: added ${is}`];
      if (is === undefined) return [`${name}: removed ${was}`];
      return [`${name}: ${was} became ${is}`];
    }
    const [old, now] = [was, is].map((value) => JSON.parse(value).split(' '));
    const removed = old.filter((one) => !now.includes(one)).map((one) => `-${one}`);
    const added = now.filter((one) => !old.includes(one)).map((one) => `+${one}`);
    return [`class: ${[...removed, ...added].join(' ')}`];
  });
}

/** The differing lines of two pages, as Git finds them: `{ line, removed, added }`. */
function hunks(before, after) {
  const git = spawnSync(
    'git',
    ['diff', '--no-index', '--no-ext-diff', '--no-color', '--text', '-U0', before, after],
    { encoding: 'utf8', maxBuffer: 1 << 30 },
  );
  if (git.status !== 0 && git.status !== 1) throw new Error(git.stderr || String(git.error));
  return git.stdout
    .split(/^@@ /m)
    .slice(1)
    .map((hunk) => {
      const lines = hunk.split('\n');
      const starting = (sign) =>
        lines
          .slice(1)
          .filter((line) => line.startsWith(sign))
          .map((line) => line.slice(1));
      return {
        line: Number(/\+(\d+)/.exec(lines[0])[1]),
        removed: starting('-'),
        added: starting('+'),
      };
    });
}

/**
 * `type` allows every change of the attribute, `type: added` each value it is added with, and any
 * other text that change alone: `class: -flex` does not allow `class: -flex -ui-button`.
 */
const allows = (allowed, change) => {
  const [, attribute, kind] = /^([^\s:]+): (added|removed)? ?/.exec(change) ?? [];
  return allowed.some(
    (one) => one === change || one === attribute || (kind && one === `${attribute}: ${kind}`),
  );
};

/**
 * Chromium draws a dotted underline in one of two ways, a hundred pixels apart by up to 15 of 255.
 * A picture differs when a pixel is further off than that, or when more of them are off at all.
 */
const [FAINT, FEW] = [16, 200];

/** Where two pictures differ: how many pixels, and the box around them. */
async function pixels(before, after) {
  const { default: sharp } = await import('sharp');
  const [a, b] = await Promise.all(
    [before, after].map((file) => sharp(file).raw().toBuffer({ resolveWithObject: true })),
  );
  const { width, height, channels } = a.info;
  if (width !== b.info.width || height !== b.info.height) return 'another size';
  let [count, most, left, top, right, bottom] = [0, 0, width, height, 0, 0];
  for (let at = 0; at < a.data.length; at += channels) {
    if (a.data.compare(b.data, at, at + channels, at, at + channels) === 0) continue;
    for (let part = at; part < at + channels; part += 1)
      most = Math.max(most, Math.abs(a.data[part] - b.data[part]));
    const x = (at / channels) % width;
    const y = Math.floor(at / channels / width);
    count += 1;
    [left, top] = [Math.min(left, x), Math.min(top, y)];
    [right, bottom] = [Math.max(right, x), Math.max(bottom, y)];
  }
  if (most <= FAINT && count <= FEW) return undefined;
  return `${count} px in ${right - left + 1}×${bottom - top + 1} at ${left},${top}`;
}

/**
 * `missing` are the files that only one folder has, `changes` the places of each change of the HTML
 * and `allowed` those of the allowed ones, `pictures` what differs in each picture.
 */
export async function compareLooks(before, after, allowed = []) {
  const [a, b] = [before, after].map((folder) => {
    const files = readdirSync(folder).filter((file) => /\.(html|png)$/.test(file));
    // A screen that failed is missing from the folder, and may be missing from both.
    if (!existsSync(path.join(folder, FINISHED)))
      throw new Error(`${folder} holds no finished look.`);
    if (files.length === 0) throw new Error(`${folder} holds no pages.`);
    return files.sort();
  });
  const missing = [
    ...a.filter((file) => !b.includes(file)).map((file) => `${file} is only in ${before}`),
    ...b.filter((file) => !a.includes(file)).map((file) => `${file} is only in ${after}`),
  ];
  const found = { compared: 0, missing, changes: new Map(), allowed: new Map(), pictures: [] };
  for (const file of a.filter((name) => b.includes(name))) {
    const [old, now] = [path.join(before, file), path.join(after, file)];
    found.compared += 1;
    if (readFileSync(old).equals(readFileSync(now))) continue;
    if (file.endsWith('.png')) {
      const differs = await pixels(old, now);
      if (differs) found.pictures.push(`${file}: ${differs}`);
      continue;
    }
    for (const { line, removed, added } of hunks(old, now)) {
      const record = (change, at) => {
        const places = allows(allowed, change) ? found.allowed : found.changes;
        places.set(change, [...(places.get(change) ?? []), `${file}:${at}`]);
      };
      if (removed.length === added.length) {
        removed.forEach((was, index) =>
          changesOf(was, added[index]).forEach((change) => record(change, line + index)),
        );
      } else {
        const both = [
          ...removed.map((one) => `- ${one.trim()}`),
          ...added.map((one) => `+ ${one.trim()}`),
        ];
        record(both.join('\n    '), line);
      }
    }
  }
  return found;
}

/** `3 × change`, the most frequent first, each with the first place that has it. */
const listed = (changes) =>
  [...changes]
    .sort(([, a], [, b]) => b.length - a.length)
    .map(([change, places]) => `${places.length} × ${change}\n    first in ${places[0]}`);

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: { allow: { type: 'string', multiple: true, default: [] } },
  });
  if (positionals.length !== 2) {
    console.error('Usage: npm run look:compare -- <before> <after> [--allow <change>]...');
    process.exit(2);
  }
  const from = process.env.INIT_CWD ?? '.';
  const found = await compareLooks(
    ...positionals.map((folder) => path.resolve(from, folder)),
    values.allow,
  );
  const show = (title, lines) => {
    if (lines.length > 0) console.log(`${title}\n  ${lines.join('\n  ')}\n`);
  };
  show('Missing', found.missing);
  show('Changes', listed(found.changes));
  show('Pictures', found.pictures);
  show('Allowed', listed(found.allowed));
  const differs = found.missing.length + found.changes.size + found.pictures.length;
  console.log(
    `${found.compared} files compared, ${differs ? 'and they differ' : 'no difference'}.`,
  );
  process.exitCode = differs ? 1 : 0;
}
