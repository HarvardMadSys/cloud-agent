// Splits a growing Markdown text into top-level blocks, so a streaming answer parses only what it
// is still writing (whole-text parsing cost 64 ms per piece at 40 KB).
// What renders is exactly what parsing the whole text renders: a block settles only behind a
// boundary no appended text can move (`settledLine`). A text that defines a link reference or
// footnote is rendered whole, since those change rendering anywhere in it; so is one holding
// U+FEFF, which the parser drops only at the start of what it parses, and one that nests too deeply
// or holds too much to parse.

import remarkGfm from 'remark-gfm';
import remarkParse from 'remark-parse';
import { unified, type PluggableList, type Processor } from 'unified';

import { costsTooMuch, MAX_BLOCKS } from './markdownCost';
import { nestsTooDeep } from './markdownNesting';

/**
 * The remark plugins all Markdown renders with, blocks included. One that makes an SVG element
 * needs `SVG_NAMES_RULE` in `next.config.js` to go.
 */
export const REMARK_PLUGINS: PluggableList = [remarkGfm];

/** The parser react-markdown builds for `remarkPlugins={REMARK_PLUGINS}`. */
const parser = unified().use(remarkParse).use(REMARK_PLUGINS).freeze();

type MarkdownTree = ReturnType<typeof parser.parse>;
type MarkdownNode = MarkdownTree['children'][number];

export interface MarkdownBlock {
  /** Where the block starts in the text: its identity while the text grows. */
  key: number;
  /** The block's text, up to the next block's first line. */
  source: string;
  /** Where the parsed text starts in the whole text: what the tree's positions count from. */
  origin?: number;
  /**
   * The parsed block. Without it react-markdown parses `source`, and no part of the block can be
   * drawn (`markdownReveal.ts`).
   */
  tree?: MarkdownTree;
}

export interface MarkdownOutline {
  text: string;
  blocks: readonly MarkdownBlock[];
  /** How many leading blocks no appended text can change. */
  settledBlocks: number;
  /** Where those blocks end, which is where the next parse starts. */
  settledLength: number;
  /** The text stays whole while it grows. */
  whole: boolean;
}

const BLANK = /^[ \t]*$/;
const LINE_END = /[\n\r]/;
const CONTAINERS = new Set(['blockquote', 'list', 'listItem']);

/** Where `node`'s line starts, from its column (counted from 1) without scanning back. */
function lineOf(node: MarkdownNode): number | undefined {
  const start = node.position?.start;
  return start?.offset === undefined ? undefined : start.offset - (start.column - 1);
}

/** Whether the line that ends at `end` is blank. */
function blankLineEndingAt(text: string, end: number): boolean {
  for (let index = end - 1; index >= 0; index -= 1) {
    const char = text[index];
    if (char === '\n' || char === '\r') return true;
    if (char !== ' ' && char !== '\t') return false;
  }
  return true;
}

/**
 * Where `node`'s line starts, when no text appended later can move the boundary in front of it;
 * otherwise null.
 * A blank line closes every block before it except a list, fence, indented block or HTML block;
 * the parser starting a new top-level block here means the line continues none of them, which a
 * complete line settles. Without the blank line the next line can still matter: a paragraph's line
 * becomes a table header when a delimiter row follows.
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

/** What a character reference such as `&amp;` writes, which for a few names is two characters. */
export function referenceText(reference: string): string {
  const [paragraph] = parser.parse(reference).children;
  const text = paragraph?.type === 'paragraph' ? paragraph.children[0] : undefined;
  return text?.type === 'text' ? text.value : reference;
}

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

/** A settled block keeps its text, and its tree only until all of it is within the `shown` text. */
function settled(block: MarkdownBlock, shown: number): MarkdownBlock {
  const { key, source, origin, tree } = block;
  if (tree === undefined || origin === undefined) return block;
  const end = tree.children.at(-1)?.position?.end.offset ?? 0;
  return origin + end > shown ? block : { key, source };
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
 * The blocks of a parsed tail, one per top-level node, except that the first `grouped` nodes form
 * one block.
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
    origin: offset,
    tree: { type: 'root', children: nodes.slice(from, to) },
  });
  const blocks = grouped > 0 ? [block(0, grouped)] : [];
  for (let index = grouped; index < nodes.length; index += 1) blocks.push(block(index, index + 1));
  return blocks;
}

/**
 * Split `text` into blocks, keeping what `previous` settled when `text` only extends it. A text
 * seen for the first time, or replaced, is one block. `shown` is how much of it is drawn.
 */
export function outlineMarkdown(
  previous: MarkdownOutline | null,
  text: string,
  shown = text.length,
): MarkdownOutline {
  if (previous?.text === text) return previous;
  const grew = previous !== null && text.startsWith(previous.text);
  if (!grew || previous.whole) return wholeText(text, grew);
  const offset = previous.settledLength;
  const tail = text.slice(offset);
  // What settled is not parsed again, but React goes over all these blocks for each piece.
  const counted = previous.settledBlocks > MAX_BLOCKS ? text : tail;
  if (tail.includes('\uFEFF') || nestsTooDeep(tail) || costsTooMuch(counted)) {
    return wholeText(text, true);
  }
  const tree = parser.parse(tail);
  const starts = tree.children.map((node) => node.position?.start.offset);
  if (definesReferences(tree) || starts.includes(undefined)) return wholeText(text, true);
  const [cut, cutLine] = firstOpen(tail, tree.children);
  // What settles from a whole rendering stays one block under its key, so React keeps that DOM and
  // a reader's selection in it.
  const renderedWhole = previous.blocks.length === 1 && previous.blocks[0].tree === undefined;
  const grouped = renderedWhole && previous.settledBlocks === 0 ? cut : 0;
  return {
    text,
    blocks: [
      ...previous.blocks.slice(0, previous.settledBlocks).map((block) => settled(block, shown)),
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

export function blockPlugins(block: MarkdownBlock): PluggableList {
  return block.tree === undefined
    ? REMARK_PLUGINS
    : [...REMARK_PLUGINS, [preparsedTree, block.tree]];
}
