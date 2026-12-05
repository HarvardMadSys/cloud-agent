// Splits a growing Markdown text into top-level blocks, so that a streaming
// answer parses only what it is still writing.
//
// An answer used to be parsed whole on every streamed piece, so each piece cost
// more than the one before: 8 ms at 2 KB and 64 ms at 40 KB in Chrome. Blocks
// before a settled boundary can no longer change, so they keep what they were
// parsed into, and only the text after the last such boundary is parsed again.
//
// What renders is exactly what parsing the whole text renders. A block settles
// only behind a boundary that no appended text can move (`settledLine`), and a
// text that defines a link reference or a footnote is rendered whole, because
// a definition changes how references anywhere in the text render and
// footnotes are numbered and collected across all of it. So is a text holding
// U+FEFF: the parser drops one that starts the text it parses, so a block that
// starts with one would parse as something else on its own.

import remarkGfm from 'remark-gfm';
import remarkParse from 'remark-parse';
import { unified, type PluggableList, type Processor } from 'unified';

/**
 * The remark plugins all Markdown here renders with. Blocks are parsed with
 * them too, so a block's tree is the one react-markdown would build from its
 * text.
 */
export const REMARK_PLUGINS: PluggableList = [remarkGfm];

/** The parser react-markdown builds for `remarkPlugins={REMARK_PLUGINS}`. */
const parser = unified().use(remarkParse).use(REMARK_PLUGINS).freeze();

type MarkdownTree = ReturnType<typeof parser.parse>;
type MarkdownNode = MarkdownTree['children'][number];

/** One top-level block of a text, or the whole text. */
export interface MarkdownBlock {
  /** Where the block starts in the text: its identity while the text grows. */
  key: number;
  /** The block's text, from its first line to the next block's. */
  source: string;
  /** The block, already parsed. Without it react-markdown parses `source`. */
  tree?: MarkdownTree;
}

/** How one version of a text was split, which the next version builds on. */
export interface MarkdownOutline {
  text: string;
  blocks: readonly MarkdownBlock[];
  /** How many leading blocks no appended text can change. */
  settledBlocks: number;
  /** Where those blocks end in the text, which is where the next parse starts. */
  settledLength: number;
  /** The text defines references or holds U+FEFF, so it stays whole while it grows. */
  whole: boolean;
}

const BLANK = /^[ \t]*$/;
const LINE_END = /[\n\r]/;
const CONTAINERS = new Set(['blockquote', 'list', 'listItem']);

/**
 * Where `node`'s line starts. The parser counts columns from 1 on each line, so
 * this takes no scan back through the text for the line break before it.
 */
function lineOf(node: MarkdownNode): number | undefined {
  const start = node.position?.start;
  return start?.offset === undefined ? undefined : start.offset - (start.column - 1);
}

/** Whether the line that ends at `end` holds nothing but spaces and tabs. */
function blankLineEndingAt(text: string, end: number): boolean {
  for (let index = end - 1; index >= 0; index -= 1) {
    const char = text[index];
    if (char === '\n' || char === '\r') return true;
    if (char !== ' ' && char !== '\t') return false;
  }
  return true;
}

/**
 * Where `node`'s line starts, when no text appended later can move the
 * boundary in front of it; otherwise null.
 *
 * A blank line closes every block before it except a list, a fence, an
 * indented block or an HTML block, which the next line may still continue.
 * The parser put a new top-level block on this line because the line continues
 * none of them, and once the line is complete nothing after it can change
 * that. Without the blank line the answer can depend on more than the line: a
 * paragraph's next line becomes a table's header only when the line after it
 * is a delimiter row.
 */
function settledLine(text: string, node: MarkdownNode): number | null {
  const start = node.position?.start.offset;
  const line = lineOf(node);
  if (start === undefined || line === undefined) return null;
  if (line === 0 || text[line - 1] !== '\n' || !BLANK.test(text.slice(line, start))) return null;
  const previousEnd = text[line - 2] === '\r' ? line - 2 : line - 1;
  if (!blankLineEndingAt(text, previousEnd)) return null;
  return LINE_END.test(text.slice(start)) ? line : null;
}

/** Whether the text defines a link reference or a footnote anywhere. */
function definesReferences(tree: MarkdownTree): boolean {
  const pending: { type: string; children?: unknown[] }[] = [...tree.children];
  for (let node = pending.pop(); node !== undefined; node = pending.pop()) {
    if (node.type === 'definition' || node.type === 'footnoteDefinition') return true;
    if (CONTAINERS.has(node.type) && node.children) {
      pending.push(...(node.children as { type: string; children?: unknown[] }[]));
    }
  }
  return false;
}

function wholeText(text: string, whole: boolean): MarkdownOutline {
  return { text, blocks: [{ key: 0, source: text }], settledBlocks: 0, settledLength: 0, whole };
}

/** A settled block keeps its text, not its tree: it renders again only if links change. */
function settled(block: MarkdownBlock): MarkdownBlock {
  return block.tree === undefined ? block : { key: block.key, source: block.source };
}

/** The first node that may still change and where its line starts; 0 and 0 when all may. */
function firstOpen(tail: string, nodes: readonly MarkdownNode[]): [number, number] {
  for (let index = nodes.length - 1; index > 0; index -= 1) {
    const line = settledLine(tail, nodes[index]);
    if (line !== null) return [index, line];
  }
  return [0, 0];
}

/**
 * The blocks of a parsed tail, one per top-level node, except that the first
 * `grouped` nodes form one block.
 */
function tailBlocks(
  tail: string,
  offset: number,
  nodes: readonly MarkdownNode[],
  starts: readonly number[],
  grouped: number,
): MarkdownBlock[] {
  const lines = nodes.map((node) => lineOf(node) as number);
  const block = (from: number, to: number): MarkdownBlock => ({
    // The text's first block keeps the key the whole text rendered under.
    key: offset === 0 && from === 0 ? 0 : offset + starts[from],
    source: tail.slice(lines[from], lines[to] ?? tail.length),
    tree: { type: 'root', children: nodes.slice(from, to) },
  });
  const blocks = grouped > 0 ? [block(0, grouped)] : [];
  for (let index = grouped; index < nodes.length; index += 1) blocks.push(block(index, index + 1));
  return blocks;
}

/**
 * Split `text` into blocks, keeping what `previous` settled when `text` only
 * extends it.
 *
 * A text seen for the first time, or replaced rather than extended, is one
 * block that react-markdown parses as it always did: a message that never
 * grows gains nothing from being split.
 */
export function outlineMarkdown(previous: MarkdownOutline | null, text: string): MarkdownOutline {
  if (previous?.text === text) return previous;
  const grew = previous !== null && text.startsWith(previous.text);
  if (!grew || previous.whole) return wholeText(text, grew);
  const offset = previous.settledLength;
  const tail = text.slice(offset);
  if (tail.includes('\uFEFF')) return wholeText(text, true);
  const tree = parser.parse(tail);
  const starts = tree.children.map((node) => node.position?.start.offset);
  if (definesReferences(tree) || starts.includes(undefined)) return wholeText(text, true);
  const [cut, cutLine] = firstOpen(tail, tree.children);
  // Rendered whole until now, what settles stays one block, under the key and
  // element keys it rendered with: React keeps that DOM, and a reader's
  // selection in it, instead of building it again block by block.
  const renderedWhole = previous.blocks.length === 1 && previous.blocks[0].tree === undefined;
  const grouped = renderedWhole && previous.settledBlocks === 0 ? cut : 0;
  return {
    text,
    blocks: [
      ...previous.blocks.slice(0, previous.settledBlocks).map(settled),
      ...tailBlocks(tail, offset, tree.children, starts as number[], grouped),
    ],
    settledBlocks: previous.settledBlocks + (grouped > 0 ? 1 : cut),
    settledLength: offset + cutLine,
    whole: false,
  };
}

/** Make react-markdown render `tree` instead of parsing its text again. */
function preparsedTree(this: Processor, tree: MarkdownTree): undefined {
  this.parser = () => tree;
}

/** The remark plugins that render `block`: the usual ones, and its tree when it has one. */
export function blockPlugins(block: MarkdownBlock): PluggableList {
  return block.tree === undefined
    ? REMARK_PLUGINS
    : [...REMARK_PLUGINS, [preparsedTree, block.tree]];
}
