// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';

import { UserMessage } from './MessageBubbles';
import { SentText } from './SentText';

afterEach(cleanup);

const shown = (text: string) => render(<SentText text={text} />).container;

it.each([
  ['marks', 'Fix __init__.py and 2*3*4 &amp; &lt;b&gt; snake_case_x \\* ~~a~~ <b>&amp;'],
  ['lines', '# not a heading\n- item [x](y)\n\n\n1) one\n    indented\ttab\nlast  \n'],
  ['a table', '| a | b |\n|---|---|\n| 1 | 2 |'],
  ['a definition', '[ref]: https://example.org/a\nfollowed by text'],
  ['a fence', 'Run:\n```bash\necho  "https://example.org"\n```\nthen __stop__'],
  ['a fence that nothing closes', 'Run:\n```\necho __hi__'],
  ['Windows lines', 'a\r\n```\r\ncode\r\n```\r\nb'],
])('shows %s character for character', (_name, text) => {
  expect(shown(text).textContent).toBe(text);
});

it('draws no element that Markdown would, in a message as in what holds it', () => {
  const { container } = render(<UserMessage text={'# a\n- __init__.py\n> b\n`c` &amp;'} />);
  expect(container.querySelector('h3, ul, li, strong, blockquote, code')).toBeNull();
  expect(container).toHaveTextContent('# a - __init__.py > b `c` &amp;');
});

it('keeps the Markdown of what an agent wrote', () => {
  render(<UserMessage text="Read **all** of it" markdown />);
  expect(screen.getByText('all').tagName).toBe('STRONG');
});

it('links an address without the marks around it', () => {
  shown(
    'See https://example.org/a_b?q=1&amp=2, (https://example.org/c). [d](https://example.org/d) ' +
      '**https://example.org/e** https://example.org/F_(g) 见https://example.org/h，然后',
  );
  const links = screen.getAllByRole('link');
  expect(links.map((link) => link.getAttribute('href'))).toEqual([
    'https://example.org/a_b?q=1&amp=2',
    'https://example.org/c',
    'https://example.org/d',
    'https://example.org/e',
    'https://example.org/F_(g)',
    'https://example.org/h',
  ]);
  for (const link of links) {
    expect(link).toHaveTextContent(link.getAttribute('href')!);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  }
});

it.each([
  [
    'Markdown before Chinese',
    '请按[文档](https://example.org/doc)里的步骤做',
    ['https://example.org/doc'],
  ],
  [
    'an address named by itself',
    '[https://github.com/a/b/issues/1](https://github.com/a/b/issues/1)',
    ['https://github.com/a/b/issues/1', 'https://github.com/a/b/issues/1'],
  ],
  [
    'two links with no space between',
    '[a](https://example.org/a)/[b](https://example.org/b)',
    ['https://example.org/a', 'https://example.org/b'],
  ],
  ['brackets in brackets', '(see https://example.org/F_(g))', ['https://example.org/F_(g)']],
  [
    'brackets that open twice',
    '(https://example.org/F_(g_(h)).)',
    ['https://example.org/F_(g_(h))'],
  ],
])('ends an address where its bracket closes: %s', (_name, text, addresses) => {
  expect(shown(text).textContent).toBe(text);
  const links = screen.getAllByRole('link');
  expect(links.map((link) => link.getAttribute('href'))).toEqual(addresses);
  expect(links.map((link) => link.textContent)).toEqual(addresses);
});

it('links no other scheme, and no scheme alone', () => {
  shown('https://... http:// javascript:alert(1) [x](javascript:alert(1)) file:///workspace/a.md');
  expect(screen.queryByRole('link')).toBeNull();
});

it('gives a fenced block the font of code, with its fences and without links', () => {
  const container = shown(
    'Run\n```bash\ncurl https://example.org\n```\nthen\n````\n```\ninner\n```\n````\nend',
  );
  expect([...container.querySelectorAll('code')].map((code) => code.textContent)).toEqual([
    '```bash\ncurl https://example.org\n```',
    '````\n```\ninner\n```\n````',
  ]);
  expect(screen.queryByRole('link')).toBeNull();
});
