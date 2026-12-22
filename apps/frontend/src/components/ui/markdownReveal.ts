// The start of a parsed Markdown text, so that an answer can be drawn up to a place inside what
// has arrived. The text is parsed once, when it arrives, and the cut is made in the parsed tree:
// moving the cut parses nothing, and half of a mark such as `**bold**` is not drawn as typed when
// the other half is there.

import type { MarkdownBlock, MarkdownOutline } from './markdownBlocks';

/** What a cut reads of a parsed node. */
interface CutNode {
  type: string;
  value?: string;
  children?: CutNode[];
  position?: { start: { offset?: number }; end: { offset?: number } };
}

/** `nodes` up to the first that `end` cuts, and what that one shows. */
function cutNodes(nodes: readonly CutNode[], source: string, end: number): CutNode[] {
  const kept: CutNode[] = [];
  for (const node of nodes) {
    const part = cutNode(node, source, end);
    if (part !== null) kept.push(part);
    if (part !== node) break;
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
    const children = cutNodes(node.children, source, end);
    return children.length > 0 ? { ...node, children } : null;
  }
  const value = cutValue(node, source.slice(from, end));
  if (value === undefined) return node;
  // An empty code block is still a box; any other node without text shows nothing.
  return value === '' && node.type !== 'code' ? null : { ...node, value };
}

/** The part of a node's own text that `source`, the start of its Markdown, holds. */
function cutValue({ type, value = '' }: CutNode, source: string): string | undefined {
  if (type === 'text') return value.slice(0, source.length);
  if (type === 'inlineCode') return value.slice(0, source.length - 1); // Less its backtick.
  if (type === 'code') {
    const begun = source.split('\n').length - (/^(?:`{3}|~{3})/.test(source) ? 1 : 0);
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
    // Without its tree a block is drawn whole: it settled before the newest piece came.
    if (tree === undefined || origin === undefined) {
      drawn.push(block);
      continue;
    }
    const nodes = tree.children as CutNode[];
    const kept = cutNodes(nodes, text.slice(origin), shown - origin);
    if (kept.length === nodes.length && kept.at(-1) === nodes.at(-1)) {
      drawn.push(block);
      continue;
    }
    if (kept.length > 0) {
      drawn.push({
        ...block,
        // Shorter than the block's own, so it is drawn again as the cut moves on.
        source: text.slice(block.key, shown),
        tree: { type: 'root', children: kept as typeof tree.children },
      });
    }
    break;
  }
  return drawn;
}
