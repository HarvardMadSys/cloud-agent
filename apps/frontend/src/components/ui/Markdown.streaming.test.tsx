// @vitest-environment jsdom
// A growing Markdown text is parsed a block at a time (markdownBlocks.ts). It must render exactly
// what parsing the whole text renders, wherever the stream stops.

import { StrictMode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { flushSync } from 'react-dom';
import ReactMarkdown from 'react-markdown';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { Markdown, markdownOptions } from './Markdown';
import {
  blockPlugins,
  outlineMarkdown,
  REMARK_PLUGINS,
  type MarkdownBlock,
  type MarkdownOutline,
} from './markdownBlocks';

const SAMPLES: Record<string, string> = {
  prose: [
    '## Summary',
    '',
    'The fix keeps **settled** blocks and parses `only the tail`, see [the review](https://x.test/r).',
    'A second line of the same paragraph  ',
    'after a hard break, and a backslash\\',
    'break.',
    '',
    'Setext title',
    '============',
    '',
    'Closing words with *emphasis* and ~~strike~~.',
  ].join('\n'),
  'open fences': [
    'Run this:',
    '',
    '```python',
    'def total(values: list[int]) -> dict[str, int]:',
    '',
    'return {"sum": sum(values)}',
    '',
    '    indented inside the fence',
    '```',
    '',
    '~~~',
    'tilde fence',
    '',
    '```',
    'still inside the tilde fence',
    '~~~',
    '',
    '```js`x',
    'not a fence: its info string has a backtick',
    '',
    '````md',
    '```',
    'a shorter fence does not close it',
    '````',
    '',
    'After the fences.',
    '',
    '```ts',
    'const open = "fence never closed";',
    '',
    'export default open;',
  ].join('\n'),
  'nested lists': [
    '- first',
    '  1. nested one',
    '  2. nested two',
    '',
    '     continued paragraph of two',
    '- second with code:',
    '',
    '  ```bash',
    '  npm test',
    '',
    '  npm run build',
    '  ```',
    'lazy continuation of the paragraph above? no, after a fence',
    '',
    '- third',
    '',
    'A paragraph ends the list.',
    '',
    '3. starts at three',
    '4. four',
    '',
    '1.',
    '',
    '* star item',
    '*',
    '* after an empty item',
    '',
    '+ plus list',
    '+ lazy',
    'continuation line',
  ].join('\n'),
  tables: [
    '| Column | Align | Code |',
    '| :----- | ----: | :--: |',
    '| a | 1 | `x \\| y` |',
    '| b | 2 | **z** |',
    'a row without pipes at the edge',
    '',
    'Text right before a table',
    '| h1 | h2 |',
    '| -- | -- |',
    '| c1 | c2 |',
    '',
    '| not | a | table |',
    '| --- | --- |',
    '',
    'After the tables.',
  ].join('\n'),
  'block quotes': [
    '> A quote with a list:',
    '> - one',
    '> - two',
    'lazy line inside the quote',
    '',
    '> A second quote',
    '>',
    '> ```',
    '> quoted code',
    '> ```',
    '',
    '> > nested',
    '> back out',
  ].join('\n'),
  'html blocks': [
    '<details>',
    '<summary>More</summary>',
    '',
    'Hidden **markdown**',
    '</details>',
    '',
    '<!-- a comment',
    '',
    'spanning a blank line -->',
    '',
    '<pre>',
    'preformatted',
    '',
    'still pre',
    '</pre>',
    '',
    '<custom-element>',
    '',
    'After the HTML.',
  ].join('\n'),
  'indented code': [
    'Paragraph.',
    '',
    '    code line one',
    '',
    '    code after a blank line',
    '\tcode after a tab',
    'Flush paragraph after code.',
    '',
    '    final code',
  ].join('\n'),
  'interruptions without blank lines': [
    'A paragraph',
    '# then a heading',
    'then text',
    '```',
    'a fence',
    '```',
    '- a list',
    '> a quote',
    '***',
    'text',
    '---',
    'became a setext heading',
    '<div>',
    'html block',
  ].join('\n'),
  'lines that change meaning as they grow': [
    '1. one',
    '',
    '1. still the same list',
    '',
    '- a',
    '',
    '-',
    '',
    '- b',
    '',
    'text',
    '',
    '#hashtag is a paragraph',
    '',
    '#',
    '',
    '| x |',
    '| - |',
    '',
    '---',
    '',
    '***bold italic***',
  ].join('\n'),
  'task lists and autolinks': [
    '- [ ] open task',
    '- [x] done task',
    '',
    'Visit www.example.com or https://example.com/a_b, mail me@example.com.',
    '',
    '![badge](https://img.test/b.svg) and [![nested](a.svg)](https://ci.test)',
    '',
    'Footnote-like [^1] text with no definition.',
  ].join('\n'),
  'crlf line endings': [
    '# Title',
    '',
    'First paragraph.',
    '',
    '- item one',
    '- item two',
    '',
    '```',
    'code',
    '',
    'more code',
    '```',
    '',
    'Last.',
  ].join('\r\n'),
  'byte order marks': [
    'Text before a line that starts with U+FEFF.',
    '',
    '\uFEFF```python',
    'not a fence: inside a text the mark is a character',
    '',
    '\uFEFF# not a heading either',
    '',
    'Last.',
  ].join('\n'),
  'reference definitions': [
    'See [the docs][docs] and [docs].',
    '',
    'More text in between.',
    '',
    '> [quoted]: https://q.test',
    '',
    'Uses [quoted] too.',
    '',
    '[docs]: https://example.com "Docs"',
  ].join('\n'),
  footnotes: [
    'A claim[^a] and another[^b].',
    '',
    'Middle paragraph.',
    '',
    '[^a]: First note.',
    '',
    '[^b]: Second note',
    '    with a continuation.',
  ].join('\n'),
};

let host: HTMLDivElement;
let root: Root;
let reference: HTMLDivElement;
let referenceRoot: Root;

beforeEach(() => {
  host = document.createElement('div');
  reference = document.createElement('div');
  document.body.append(host, reference);
  root = createRoot(host);
  referenceRoot = createRoot(reference);
});

afterEach(() => {
  root.unmount();
  referenceRoot.unmount();
  host.remove();
  reference.remove();
});

function renderWhole(text: string): string {
  flushSync(() =>
    referenceRoot.render(<ReactMarkdown {...markdownOptions(false)}>{text}</ReactMarkdown>),
  );
  return reference.innerHTML;
}

function renderStreamed(text: string, strict: boolean): string {
  const markdown = <Markdown text={text} />;
  flushSync(() => root.render(strict ? <StrictMode>{markdown}</StrictMode> : markdown));
  return (host.firstElementChild as HTMLElement).innerHTML;
}

function deepFreeze(value: unknown) {
  if (value === null || typeof value !== 'object' || Object.isFrozen(value)) return;
  Object.freeze(value);
  for (const child of Object.values(value)) deepFreeze(child);
}

function renderBlock(block: MarkdownBlock, workspaceLinks: boolean, fromTree = true): string {
  const options = markdownOptions(workspaceLinks);
  if (fromTree) options.remarkPlugins = blockPlugins(block);
  flushSync(() =>
    root.render(
      <StrictMode>
        <ReactMarkdown {...options}>{block.source}</ReactMarkdown>
      </StrictMode>,
    ),
  );
  return host.innerHTML;
}

function streamInPieces(sample: string, size: number, strict = false) {
  for (let end = Math.min(size, sample.length); ; end = Math.min(end + size, sample.length)) {
    const prefix = sample.slice(0, end);
    expect(renderStreamed(prefix, strict), JSON.stringify(prefix)).toBe(renderWhole(prefix));
    if (end === sample.length) return;
  }
}

describe('a streamed answer renders what its whole text renders', () => {
  for (const [name, sample] of Object.entries(SAMPLES)) {
    it(`${name}, at every character`, () => streamInPieces(sample, 1));

    it(`${name}, in pieces that settle several blocks at once`, () => {
      for (const size of [7, 23, 64]) {
        root.unmount();
        root = createRoot(host);
        streamInPieces(sample, size);
      }
    });
  }

  it('renders the same when it mounts halfway through each answer', () => {
    for (const sample of Object.values(SAMPLES)) {
      root.unmount();
      root = createRoot(host);
      const half = Math.floor(sample.length / 2);
      for (let end = half; ; end = Math.min(end + 7, sample.length)) {
        const prefix = sample.slice(0, end);
        expect(renderStreamed(prefix, false), JSON.stringify(prefix)).toBe(renderWhole(prefix));
        if (end === sample.length) break;
      }
    }
  });

  it('renders the same under StrictMode, which renders each block twice from one tree', () => {
    for (const sample of Object.values(SAMPLES)) {
      root.unmount();
      root = createRoot(host);
      streamInPieces(sample, 23, true);
    }
  });

  it('renders a settled block from its text alone exactly as from its tree', () => {
    // Settled blocks keep their text, not their tree; a later render of one
    // parses that text by itself. Starting partway makes the first settled
    // block hold everything that settled while the text rendered whole.
    const starts = (sample: string) => [
      1,
      ...[3, 2, 1.5].map((part) => Math.floor(sample.length / part)),
    ];
    for (const [sample, start] of Object.values(SAMPLES).flatMap((sample) =>
      starts(sample).map((start) => [sample, start] as const),
    )) {
      let outline: MarkdownOutline | null = null;
      for (let end = start; end <= sample.length; end += 1) {
        outline = outlineMarkdown(outline, sample.slice(0, end));
      }
      const blocks = outline!.blocks.map((block) => ({ key: block.key, source: block.source }));
      const container = document.createElement('div');
      const separate = createRoot(container);
      flushSync(() =>
        separate.render(
          <>
            {blocks.map((block, index) => (
              <div key={block.key} data-block>
                {index > 0 ? '\n' : null}
                <ReactMarkdown {...markdownOptions(false)} remarkPlugins={blockPlugins(block)}>
                  {block.source}
                </ReactMarkdown>
              </div>
            ))}
          </>,
        ),
      );
      const joined = [...container.querySelectorAll('[data-block]')].map(
        (block) => block.innerHTML,
      );
      separate.unmount();
      expect(joined.join(''), sample).toBe(renderWhole(sample));
    }
  });
});

describe('what is parsed again', () => {
  const answer = Array.from(
    { length: 60 },
    (_, index) =>
      `## Step ${index}\n\nChanged \`file${index}.ts\` so the parser keeps settled blocks.\n\n` +
      `- one\n- two\n\n\`\`\`ts\nexport const step${index} = ${index};\n\`\`\``,
  ).join('\n\n');

  it('parses only the text after the settled blocks as an answer streams', () => {
    let outline: MarkdownOutline | null = null;
    let longest = 0;
    for (let end = 60; end < answer.length; end += 60) {
      const text = answer.slice(0, end);
      if (outline !== null && !outline.whole && outline.blocks.length > 1) {
        longest = Math.max(longest, text.length - outline.settledLength);
      }
      outline = outlineMarkdown(outline, text);
    }
    expect(answer.length).toBeGreaterThan(5000);
    expect(longest).toBeLessThan(400);
  });

  it('keeps what settled, as one block for what settled while it rendered whole', () => {
    const first = outlineMarkdown(outlineMarkdown(null, '# A'), '# A\n\nPara one.\n\nPara two.\n');
    expect(first.blocks.map((block) => [block.key, block.source])).toEqual([
      [0, '# A\n\nPara one.\n\n'],
      [16, 'Para two.\n'],
    ]);
    expect(first.settledBlocks).toBe(1);
    const second = outlineMarkdown(first, '# A\n\nPara one.\n\nPara two.\n\nPara three.\n');
    expect(second.blocks.map((block) => [block.key, block.source])).toEqual([
      [0, '# A\n\nPara one.\n\n'],
      [16, 'Para two.\n\n'],
      [27, 'Para three.\n'],
    ]);
    expect(second.settledBlocks).toBe(2);
    expect(second.blocks[0].tree).toBeUndefined();
  });

  it('keeps the tree of a settled block until all of it is drawn', () => {
    const paragraphs = Array.from({ length: 20 }, (_, index) => `Paragraph ${index}.\n\n`);
    let outline = outlineMarkdown(null, 'P');
    for (let count = 2; count <= paragraphs.length; count += 1) {
      const text = paragraphs.slice(0, count).join('');
      const shown = text.length - 50;
      outline = outlineMarkdown(outline, text, shown);
      const kept = outline.blocks.slice(0, outline.settledBlocks).filter((block) => block.tree);
      expect(kept.length).toBeLessThanOrEqual(4);
      for (const { key, source, tree } of outline.blocks) {
        if (key + source.trimEnd().length > shown) expect(tree).toBeDefined();
      }
    }
    expect(outline.settledBlocks).toBeGreaterThan(15);
  });

  it('settles nothing behind a line that could still continue the block before it', () => {
    const listed = outlineMarkdown(outlineMarkdown(null, '1. a'), '1. a\n\n1');
    expect(listed.settledBlocks).toBe(0);
    // Without a blank line, the next line decides what this one is.
    const table = outlineMarkdown(outlineMarkdown(null, 'text'), 'text\n| a |\n| - |\n');
    expect(table.settledBlocks).toBe(0);
  });

  it('splits CRLF and CR text at the lines it splits LF text', () => {
    // Blank lines may hold spaces and tabs. A block settles only behind a line
    // that ends in LF, so text with lone CRs settles nothing but still splits.
    const lines = ['# A', '', 'Para one.', ' \t', 'Para two.', '', 'Para three.', ''];
    for (const [eol, settledBlocks] of [
      ['\n', 3],
      ['\r\n', 3],
      ['\r', 0],
    ] as const) {
      let outline: MarkdownOutline | null = null;
      for (let count = 1; count <= lines.length; count += 1) {
        outline = outlineMarkdown(outline, lines.slice(0, count).join(eol));
      }
      const { blocks, text, settledLength } = outline!;
      expect(blocks.map((block) => block.source.replaceAll(eol, '\n'))).toEqual([
        '# A\n\n',
        'Para one.\n \t\n',
        'Para two.\n\n',
        'Para three.\n',
      ]);
      expect(outline!.settledBlocks, JSON.stringify(eol)).toBe(settledBlocks);
      expect(text.length - settledLength).toBe(
        settledBlocks ? `Para three.${eol}`.length : text.length,
      );
    }
  });

  it('renders a text holding U+FEFF whole', () => {
    // The parser drops a U+FEFF that starts what it parses: parsed on its own,
    // a block starting with one would be a heading here.
    const text = 'Text.\n\n\uFEFF# Not a heading\n';
    const outline = outlineMarkdown(outlineMarkdown(null, 'Text.'), text);
    expect([outline.whole, outline.blocks]).toEqual([true, [{ key: 0, source: text }]]);
    const first = outlineMarkdown(outlineMarkdown(null, '\uFEFFText.'), '\uFEFFText.\n\nMore.\n');
    expect(first.whole).toBe(true);
  });

  it('renders a text whole once too many of its blocks have settled', () => {
    const grow = (unit: string, units: number) => {
      let outline = outlineMarkdown(null, unit);
      for (let count = 50; count <= units; count += 50) {
        outline = outlineMarkdown(outline, unit.repeat(count));
      }
      return outline;
    };
    expect(grow('a\n\n', 10_200).whole).toBe(true);
    // `costsTooMuch` counts one of the two blocks here, so whole this text would be drawn at once.
    const outline = grow('# a\nb\n\n', 5200);
    expect(outline.settledBlocks).toBeGreaterThan(10_000);
    expect(outline.whole).toBe(false);
  });

  it('renders a text that defines references whole', () => {
    const defined = outlineMarkdown(outlineMarkdown(null, 'See [x].'), 'See [x].\n\n[x]: /x\n');
    expect(defined.whole).toBe(true);
    expect(defined.blocks).toEqual([{ key: 0, source: 'See [x].\n\n[x]: /x\n' }]);
  });
});

describe('rendering a block from its tree', () => {
  it('uses the plugins that render the whole text', () => {
    // A block's plugins replace markdownOptions' own, so a plugin added to
    // markdownOptions alone would be dropped from every streamed block.
    expect(markdownOptions(false).remarkPlugins).toEqual(REMARK_PLUGINS);
    expect(markdownOptions(true).remarkPlugins).toEqual(REMARK_PLUGINS);
    const [parsed] = outlineMarkdown(outlineMarkdown(null, '# A'), '# A\n\nB.\n').blocks;
    expect(parsed.tree).toBeDefined();
    expect(blockPlugins(parsed).slice(0, -1)).toEqual(REMARK_PLUGINS);
    expect(blockPlugins({ key: 0, source: '# A' })).toEqual(REMARK_PLUGINS);
  });

  it('leaves the tree as it was, however often it renders', () => {
    // A block renders from one tree again and again: twice under StrictMode,
    // and once more when the workspace links change. Frozen, a transformer that
    // changed the tree would fail here instead of running again on its output.
    let trees = 0;
    for (const sample of Object.values(SAMPLES)) {
      const outline = outlineMarkdown(outlineMarkdown(null, sample.slice(0, 1)), sample);
      for (const block of outline.blocks.filter((block) => block.tree !== undefined)) {
        deepFreeze(block.tree);
        trees += 1;
        for (const workspaceLinks of [false, true]) {
          const parsed = renderBlock(block, workspaceLinks, false);
          expect(renderBlock(block, workspaceLinks), block.source).toBe(parsed);
        }
      }
    }
    expect(trees).toBeGreaterThan(20);
  });
});
