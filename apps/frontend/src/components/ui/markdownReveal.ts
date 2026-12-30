// The start of a parsed Markdown text, so that an answer can be drawn up to a place inside what
// has arrived. The text is parsed once, when it arrives, and the cut is made in the parsed tree:
// moving the cut parses nothing, and half of a mark such as `**bold**` is not drawn as typed when
// the other half is there.

import { referenceText, type MarkdownBlock, type MarkdownOutline } from './markdownBlocks';

/** What a cut reads of a parsed node. */
interface CutNode {
  type: string;
  value?: string;
  children?: CutNode[];
  position?: { start: { offset?: number }; end: { offset?: number } };
}

/** `nodes`, found in `from` to `to`, up to the first that `end` cuts, and what that one shows. */
function cutNodes(
  nodes: readonly CutNode[],
  source: string,
  end: number,
  from: number,
  to: number,
): CutNode[] {
  const kept: CutNode[] = [];
  for (let index = 0; index < nodes.length; index += 1) {
    const node = nodes[index];
    if (node.position === undefined) {
      // The parser finds the address in `[0, 1) see www.x.org` in the text it has parsed, and gives
      // the parts of that text no position. They are cut as the one text they were.
      const next = nodes.findIndex((other, at) => at > index && other.position !== undefined);
      const parts = nodes.slice(index, next === -1 ? nodes.length : next);
      const start = { offset: nodes[index - 1]?.position?.end.offset ?? from };
      const stop = { offset: nodes[next]?.position?.start.offset ?? to };
      const value = parts.map(textOf).join('');
      const text = { type: 'text', value, position: { start, end: stop } };
      const part = cutNode(text, source, end);
      if (part !== text) return [...kept, ...cutText(parts, part?.value?.length ?? 0)];
      kept.push(...parts);
      index += parts.length - 1;
      continue;
    }
    const part = cutNode(node, source, end);
    if (part !== null) kept.push(part);
    if (part !== node) break;
  }
  return kept;
}

function textOf({ value, children = [] }: CutNode): string {
  return value ?? children.map(textOf).join('');
}

/** `nodes` as far as the first `length` characters of their text. */
function cutText(nodes: readonly CutNode[], length: number): CutNode[] {
  const kept: CutNode[] = [];
  let left = length;
  for (const node of nodes) {
    if (left <= 0) break;
    const { length: whole } = textOf(node);
    if (whole <= left) kept.push(node);
    else if (node.children) kept.push({ ...node, children: cutText(node.children, left) });
    else kept.push({ ...node, value: node.value?.slice(0, left) });
    left -= whole;
  }
  return kept;
}

/**
 * What `node` shows of the first `end` characters of the parsed `source`; null when that is
 * nothing. A line of code and a table's row are drawn whole once they have begun: a table's columns
 * would otherwise change width with every word, and code would be coloured again.
 */
function cutNode(node: CutNode, source: string, end: number): CutNode | null {
  const from = node.position?.start.offset;
  const to = node.position?.end.offset;
  if (from === undefined || to === undefined || to <= end) return node;
  if (from >= end) return null;
  if (node.children && node.type !== 'tableRow') {
    const children = cutNodes(node.children, source, end, from, to);
    return children.length > 0 ? { ...node, children } : null;
  }
  const value = cutValue(node, source.slice(from, to), end - from);
  if (value === undefined) return node;
  // An empty code block is still a box; any other node without text shows nothing.
  return value === '' && node.type !== 'code' ? null : { ...node, value };
}

const REFERENCE = /&(?:#\d{1,7}|#x[\da-f]{1,6}|[a-z][\da-z]{1,31});/iy;
const referenceTexts = new Map<string, string>();

/** The reference that starts at `index` of `source`, and what it writes. */
function referenceAt(source: string, index: number): [string, string] | null {
  REFERENCE.lastIndex = index;
  const reference = REFERENCE.exec(source)?.[0];
  if (reference === undefined) return null;
  const text = referenceTexts.get(reference) ?? referenceText(reference);
  referenceTexts.set(reference, text);
  return [reference, text];
}

/**
 * How much of `value` the first `end` characters of its Markdown `source` write. The Markdown can
 * be longer: by the backslash of `\*`, by a reference such as `&amp;`, or by the `>` or the indent
 * in front of a continued line.
 */
function written(value: string, source: string, end: number): number {
  let at = 0;
  for (let index = 0; index < end && at < value.length; index += 1) {
    const [reference, text] = referenceAt(source, index) ?? [];
    // Inline code holds a reference as it is typed.
    if (reference && text && value.startsWith(text, at) && !value.startsWith(reference, at)) {
      at += text.length;
      index += reference.length - 1;
    } else if (source[index] === value[at]) {
      at += 1;
    }
  }
  return at;
}

/** The part of a node's own text that the first `end` characters of its `source` write. */
function cutValue({ type, value = '' }: CutNode, source: string, end: number): string | undefined {
  if (type === 'text') return value.slice(0, written(value, source, end));
  if (type === 'inlineCode') {
    const fence = source.search(/[^`]/);
    return value.slice(0, written(value, source.slice(fence), end - fence));
  }
  if (type === 'code') {
    const open = /^(?:`{3}|~{3})/.test(source) ? 1 : 0;
    const begun = source.slice(0, end).split('\n').length - open;
    return value.split('\n').slice(0, Math.max(1, begun)).join('\n');
  }
  // A table's row, an image, a break or raw HTML is drawn whole.
  return undefined;
}

/** `outline`'s blocks as far as the first `shown` characters of its text. */
export function revealedBlocks(
  { text, blocks }: MarkdownOutline,
  shown: number,
): readonly MarkdownBlock[] {
  if (shown >= text.length) return blocks;
  const drawn: MarkdownBlock[] = [];
  for (const block of blocks) {
    if (block.key >= shown) break;
    const { tree, origin } = block;
    // Without its tree a block is drawn whole. Either all of it was drawn when the newest piece
    // came, or the text is one block, as with a reference link or a footnote.
    if (tree === undefined || origin === undefined) {
      drawn.push(block);
      continue;
    }
    const nodes = tree.children as CutNode[];
    const parsed = text.slice(origin);
    const kept = cutNodes(nodes, parsed, shown - origin, 0, parsed.length);
    if (kept.length === nodes.length && kept.at(-1) === nodes.at(-1)) {
      drawn.push(block);
      continue;
    }
    if (kept.length > 0) {
      drawn.push({
        ...block,
        // Shorter than the block's own, so that a cut block is not taken for the whole one.
        source: text.slice(block.key, shown),
        tree: { type: 'root', children: kept as typeof tree.children },
      });
    }
    break;
  }
  return drawn;
}

/**
 * Whether two cuts of a block draw the same. What a cut leaves whole is the parsed node itself, and
 * a node it shortens keeps the parsed node's `position`. That is a new object with every parse, so
 * a line or a row that has become longer differs.
 */
function sameNode(one: CutNode, other: CutNode): boolean {
  if (one === other) return true;
  const { children = [] } = one;
  const { children: others = [] } = other;
  return (
    one.position === other.position &&
    one.value === other.value &&
    children.length === others.length &&
    children.every((child, index) => sameNode(child, others[index]))
  );
}

/** Whether `other` draws what `one` does: the cut can move within a line of code or a row. */
export function drawsSame(one: MarkdownBlock, other: MarkdownBlock): boolean {
  if (one.source === other.source) return true;
  if (one.tree === undefined || other.tree === undefined) return false;
  return sameNode(one.tree as CutNode, other.tree as CutNode);
}
