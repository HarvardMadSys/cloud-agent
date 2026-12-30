// @vitest-environment jsdom
// An answer still being written is drawn up to a place inside what has arrived
// (`markdownReveal.ts`): always the start of what its whole text renders.
import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { Markdown } from './Markdown';

/** Called for each block that is drawn. */
const draw = vi.hoisted(() => vi.fn());
vi.mock('./BoundedMarkdown', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./BoundedMarkdown')>();
  return {
    ...actual,
    BoundedMarkdown: (props: Parameters<typeof actual.BoundedMarkdown>[0]) => {
      draw();
      return <actual.BoundedMarkdown {...props} />;
    },
  };
});

afterEach(cleanup);

const ANSWER = [
  '## What changed',
  '',
  'The parser reads **both forms** and keeps `the older one`, see [the review](https://x.test/r).',
  'A second line with ~~struck~~ words\\',
  'and a hard break.',
  '',
  '- first item',
  '- second with *stress*',
  '  1. nested one',
  '',
  '> A quote, then',
  '> a second line.',
  '',
  '```ts',
  'export function parse(text: string) {',
  '',
  '  return text.split(",");',
  '}',
  '```',
  '',
  '| Form | Reads |',
  '| :--- | ----: |',
  '| old | yes |',
  '| new | **yes** |',
  '',
  '![A chart](https://x.test/c.png)',
  '',
  'Closing words.',
].join('\n');

/** Streams `text` in pieces of `size`, each drawn a character at a time from the last. */
function* reveal(text: string, size: number) {
  const { container, rerender } = render(<Markdown text={text.slice(0, size)} />);
  const drawn = () => container.firstElementChild as HTMLElement;
  for (let from = size; from < text.length; from += size) {
    const piece = text.slice(0, from + size);
    const whole = render(<Markdown text={piece} />);
    const target = whole.container.firstElementChild as HTMLElement;
    for (let shown = from + 1; shown <= piece.length; shown += 1) {
      rerender(<Markdown text={piece} shown={shown} />);
      yield { shown, piece, drawn: drawn(), target };
    }
    whole.unmount();
  }
}

it.each([40, 90, 400])('draws the start of the whole text, in pieces of %i', (size) => {
  for (const { shown, piece, drawn, target } of reveal(ANSWER, size)) {
    const at = JSON.stringify(piece.slice(0, shown));
    expect(target.textContent!.startsWith(drawn.textContent!.trimEnd()), at).toBe(true);
    if (shown === piece.length) expect(drawn.isEqualNode(target), at).toBe(true);
  }
});

it('draws more as the place moves on, and never less', () => {
  let last = { piece: '', length: 0 };
  for (const { piece, drawn } of reveal(ANSWER, 90)) {
    const { length } = drawn.textContent!;
    // Only a new piece can turn what was drawn as typed into a mark, which is shorter.
    if (piece === last.piece) expect(length).toBeGreaterThanOrEqual(last.length);
    last = { piece, length };
  }
});

it('draws no half of a mark whose other half has arrived', () => {
  const text = 'Start. Now **bold words** and [a link](https://x.test/long/path) end.';
  const { container, rerender } = render(<Markdown text="Start." />);
  for (let shown = 6; shown <= text.length; shown += 1) {
    rerender(<Markdown text={text} shown={shown} />);
    expect(container.textContent).not.toMatch(/[*[\]()]/);
  }
  expect(container.querySelector('a')?.textContent).toBe('a link');
});

it('draws code by the line and a table by the row', () => {
  const lead = 'Run:\n\n';
  const text = `${lead}\`\`\`sh\nnpm ci\nnpm test\n\`\`\`\n\n| a | b |\n| - | - |\n| one | two |\n`;
  const { container, rerender } = render(<Markdown text={lead} />);
  const code = new Set<string>();
  const rows = new Set<string>();
  for (let shown = lead.length; shown <= text.length; shown += 1) {
    rerender(<Markdown text={text} shown={shown} />);
    code.add(container.querySelector('pre')?.textContent ?? '');
    rows.add([...container.querySelectorAll('tr')].map((row) => row.textContent).join('|'));
  }
  expect([...code]).toEqual(['', 'npm ci', 'npm ci\nnpm test']);
  expect([...rows]).toEqual(['', 'ab', 'ab|onetwo']);
});

it.each([
  ['a line of code', '```ts\nconst first = call(one, two);\nlet second;\n```', 2],
  ['a row', '| a | b |\n| - | - |\n| some words | more words |\n| x | y |', 3],
])('draws %s once while its characters are passed', (_, block, parts) => {
  const lead = 'Run:\n\n';
  const text = lead + block;
  const { container, rerender } = render(<Markdown text={lead} />);
  rerender(<Markdown text={text} shown={lead.length} />);
  draw.mockClear();
  const seen = new Set<string>();
  for (let shown = lead.length + 1; shown < text.length; shown += 1) {
    rerender(<Markdown text={text} shown={shown} />);
    seen.add(container.innerHTML);
  }
  expect(seen.size).toBe(parts);
  expect(draw).toHaveBeenCalledTimes(parts);
});

it('draws a row again when more of it arrives', () => {
  const lead = 'Read:\n\n';
  const first = `${lead}| a | b |\n| - | - |\n| one | tw`;
  const { container, rerender } = render(<Markdown text={lead} />);
  const row = () => container.querySelector('tbody')?.textContent;
  rerender(<Markdown text={first} shown={first.length - 3} />);
  expect(row()).toBe('onetw');
  rerender(<Markdown text={`${first}o three`} shown={first.length - 2} />);
  expect(row()).toBe('onetwo three');
});

it('draws a table again when the next piece changes only how its columns stand', () => {
  const lead = 'Read:\n\n';
  const first = `${lead}| a | b |\n| - | -`;
  const { container, rerender } = render(<Markdown text={lead} />);
  const heads = () =>
    [...container.querySelectorAll('th')].map((head) => [head.textContent, head.style.textAlign]);
  rerender(<Markdown text={first} shown={first.length - 1} />);
  expect(heads()).toEqual([
    ['a', ''],
    ['b', ''],
  ]);
  rerender(<Markdown text={`${first}: |\n| one | two |`} shown={first.length} />);
  expect(heads()).toEqual([
    ['a', ''],
    ['b', 'right'],
  ]);
});

it('goes on from the same place in a block that the last piece settled', () => {
  const first = 'Intro. ';
  const second = `${first}The rest of paragraph one is rather long, with many words in it.\n\nPara two.\n`;
  const third = `${second}More.`;
  const { container, rerender } = render(<Markdown text={first} />);
  rerender(<Markdown text={second} shown={20} />);
  expect(container.textContent).toBe('Intro. The rest of p');
  for (let shown = 20; shown < third.indexOf('\n'); shown += 1) {
    rerender(<Markdown text={third} shown={shown} />);
    expect(container.textContent).toBe(third.slice(0, shown));
  }
});

it('ends at the same word where the Markdown is longer than what it writes', () => {
  const lead = 'Read:\n\n';
  const text = [
    `${lead}> Q&amp;A \\*one\\* &lt;two&gt; three`,
    '> four &foo; five &#128512; \u{1f600} six',
    '> seven `a b',
    '> c &amp; d` eight',
    '',
    `- nine &amp;&nbsp;ten ${'\u{1f600}'.repeat(9)} eleven`,
    '  twelve ``one ` two`` thirteen',
    '',
    'End.',
  ].join('\n');
  const whole = render(<Markdown text={text} />).container.textContent!;
  const { container, rerender } = render(<Markdown text={lead} />);
  const ends = [...text.matchAll(/(?<=\w|;|\*|`|\p{Emoji_Presentation})(?=\s)/gu)].map(
    ({ index }) => index,
  );
  const last: string[] = [];
  for (const shown of ends.filter((end) => end > lead.length)) {
    rerender(<Markdown text={text} shown={shown} />);
    const drawn = container.textContent!.trimEnd();
    expect(whole.startsWith(drawn)).toBe(true);
    expect(whole.slice(drawn.length), drawn).toMatch(/^(?:\s|$)/);
    last.push(drawn.split(/\s/).at(-1)!);
  }
  expect(last.join(' ')).toBe(
    'Q&A *one* <two> three four &foo; five \u{1f600} \u{1f600} six seven a b c &amp; d eight ' +
      `nine ten ${'\u{1f600}'.repeat(9)} eleven twelve one \` two thirteen`,
  );
});

it('draws an address after an open bracket word by word, like the text around it', () => {
  const lead = 'Read:\n\n';
  for (const [line, address] of [
    ['A range [0, 1) &amp; see www.x.test/a then some more words.', 'www.x.test/a'],
    ['Then **see [http://x.test/a or [www.x.test/b now** and go on.', 'http://x.test/a'],
    ['The start of [http://x.test/one', 'http://x.test/one'],
  ]) {
    const text = lead + line;
    const whole = render(<Markdown text={text} />).container.textContent!;
    const { container, rerender } = render(<Markdown text={lead} />);
    const drawn = [...text.matchAll(/(?<=\S)(?=\s)/g)].map(({ index }) => {
      rerender(<Markdown text={text} shown={index} />);
      return container.textContent!;
    });
    const words = line.replace('&amp;', '&').replaceAll('**', '').split(' ');
    expect(drawn.slice(1)).toEqual(
      words.slice(0, -1).map((_, index) => `Read:\n${words.slice(0, index + 1).join(' ')}`),
    );
    rerender(<Markdown text={text} />);
    expect(container.textContent).toBe(whole);
    expect(container.querySelector('a')?.textContent).toBe(address);
    cleanup();
  }
});

it('goes on after a reference that writes two characters', () => {
  const lead = 'Read:\n\n';
  const text = `${lead}A &fjlig;ord and a &NotEqualTilde; b, then more words.`;
  const { container, rerender } = render(<Markdown text={lead} />);
  const last = [...text.matchAll(/(?<=\S)(?=\s)/g)].map(({ index }) => {
    rerender(<Markdown text={text} shown={index} />);
    return container.textContent!.split(/\s/).at(-1);
  });
  expect(last.slice(1).join(' ')).toBe('A fjord and a \u2242\u0338 b, then more');
});

it('draws a text that defines a reference link or a footnote whole', () => {
  for (const definition of ['[x]: https://x.test', '[^x]: A note.']) {
    const lead = 'See [x] and [^x].\n\n';
    const { container, rerender } = render(<Markdown text={lead} />);
    rerender(<Markdown text={`${lead}${definition}\n\nMore words.`} shown={lead.length + 1} />);
    expect(container.textContent).toContain('More words.');
    cleanup();
  }
});

it('takes back nothing of a block that the last piece cut', () => {
  const text = '```ts\nconst first = 1;\n\nconst second = 2;\n```\n\n- one two\n- three four\n';
  for (const size of [4, 11, 25]) {
    let length = 0;
    for (const { shown, drawn } of reveal(text, size)) {
      // Words only: the end of a piece can cut a fence, whose start is drawn as typed.
      const { length: next } = drawn.textContent!.replace(/[^a-z]/g, '');
      expect(next, JSON.stringify(text.slice(0, shown))).toBeGreaterThanOrEqual(length);
      length = next;
    }
    cleanup();
  }
});

it('keeps the elements that are drawn while more of the text appears', () => {
  const lead = '# Title\n\nFirst paragraph.\n\n';
  const text = `${lead}Second paragraph, which goes on.\n\nThird.`;
  const { container, rerender } = render(<Markdown text={lead} />);
  rerender(<Markdown text={text} shown={lead.length + 7} />);
  const [first, second] = container.querySelectorAll('p');
  expect(second.textContent).toBe('Second ');
  rerender(<Markdown text={text} shown={lead.length + 17} />);
  expect(container.querySelectorAll('p')[0]).toBe(first);
  expect(container.querySelectorAll('p')[1]).toBe(second);
  rerender(<Markdown text={text} />);
  expect(container.querySelectorAll('p')[1]).toBe(second);
  expect(second.textContent).toBe('Second paragraph, which goes on.');
});
