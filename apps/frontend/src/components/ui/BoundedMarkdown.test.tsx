// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { WorkspaceMarkdown } from '@/components/features/agents/workspace/WorkspaceMarkdown';

import { Markdown } from './Markdown';
import { costsTooMuch } from './markdownCost';
import { nestsTooDeep } from './markdownNesting';

const broken = vi.hoisted(() => ({ text: null as string | null }));
vi.mock('react-markdown', async (importOriginal) => {
  const original = await importOriginal<typeof import('react-markdown')>();
  return {
    ...original,
    default: (props: Parameters<typeof original.default>[0]) => {
      if (broken.text !== null && props.children?.includes(broken.text)) throw new RangeError();
      return original.default(props);
    },
  };
});

vi.mock('./markdownCost', { spy: true });

const steps = (depth: number, indent: string) =>
  Array.from({ length: depth }, (_, level) => `${indent.repeat(level)}- step`).join('\n');

const DEEP: Record<string, string> = {
  'bullets on one line': `${'- '.repeat(3000)}x`,
  'numbers on one line': `${'1. '.repeat(3000)}x`,
  'quote marks on one line': `${'>'.repeat(5000)} x`,
  'quote marks before a line across the page': `${'>'.repeat(600)} ---`,
  'quoted lists': `${'> - '.repeat(3000)}x`,
  'lists indented line by line': steps(400, '  '),
  'lists that go on after a line across the page': `${steps(40, '  ')}\n${`${'- '.repeat(60)}\n${steps(40, '  ')}`.replace(/^/gm, ' '.repeat(80))}`,
  'lists indented with tabs': steps(400, '\t'),
  'quoted lists indented line by line': steps(400, '  ').replace(/^/gm, '> '),
  'nested emphasis': `${'*a **b '.repeat(2000)}c${' d** e*'.repeat(2000)}`,
  'one run of stars': `${'*'.repeat(5000)}x${'*'.repeat(5000)}`,
  'nested strikethrough': `${'~a ~~b '.repeat(2000)}c${' d~~ e~'.repeat(2000)}`,
  'nested images': `${'!['.repeat(2000)}x${'](u)'.repeat(2000)}`,
  'footnotes inside one another': '[^a]: b\n    '.repeat(60),
};

const COSTLY: Record<string, string> = {
  'a wide table of short rows': `${'|a'.repeat(100)}\n${'|-'.repeat(100)}\n${'|\n'.repeat(100)}`,
  'a long row under a short header': `|a|\n|-|\n${'|b'.repeat(10_000)}`,
  'full stops after an address': `https://a.example/${'.'.repeat(7200)}x`,
  'brackets that close nothing': 'a]'.repeat(5100),
  'words after a bracket that nothing closes': `[${'a '.repeat(7200)}`,
  'a quote that goes on without its mark': `> a\n${'a\n'.repeat(5000)}`,
  'paragraphs of a word': 'a\n\n'.repeat(10_100),
  'many lists on each line': `${'- '.repeat(40)}a\n`.repeat(260),
  'lines that are drawn as rules': `${'***\n'.repeat(100)}\n`.repeat(101),
  'words that indented quote marks do not part': `[${`${'a '.repeat(300)}\n    >\n`.repeat(25)}`,
  'rows under a single mark, which is no table': `|\n|-|\n${`|${'a] '.repeat(120)}\n`.repeat(30)}`,
  'a table with a line of equals signs': `|a|b|\n|-|-|\n===\n${'|c|d|\n'.repeat(3500)}`,
  'a table where a definition has its title': `[a]: b "\n|a|b|\n|-|-|\n${'|c|d|\n'.repeat(3500)}"`,
};

const MARKS = 'a **b** _c_ [d](u) ~~e~~ snake_case_name ';
const REALISTIC: Record<string, string> = {
  'a long flat list': '- item\n'.repeat(5000),
  'a list as deep as they get': steps(12, '    '),
  'a line across the page': `${'- '.repeat(120)}-\n> quoted\n\n${'* '.repeat(120)}\n`,
  'a line of tildes': '~'.repeat(100_000),
  'a drawn separator': `\`\`\`\n${'>'.repeat(200)}\n${'*'.repeat(200)}\n\`\`\``,
  'many marks in one paragraph': MARKS.repeat(250),
  'marks without another half': 'char *name;\nint *_count[\n'.repeat(500),
  'brackets across the paragraphs of a Windows file': `${'see [a\r\n\r\n'.repeat(60)}${'b] c\r\n\r\n'.repeat(60)}`,
  'a table of 1,500 rows': `| Name | Size | Note |\n|---|---|---|\n${'| a_b.c | 12 | - |\n'.repeat(1500)}`,
  'a table of links': `| Name | Status |\n|---|---|\n${'| [a_b](https://a.example/a "A b") | **[![CI](https://a.example/ci.svg)](https://a.example/ci)** |\n'.repeat(1000)}`,
  'a table of people in HTML': `<table>\n${'<tr><td align="center"><a href="https://a.example/u?v=4"><img src="https://a.example/u.png" alt="A B"/><br /><sub><b>A B</b></sub></a></td></tr>\n'.repeat(1000)}</table>\n`,
  'long paragraphs without spaces':
    `${'这是一段普通的中文说明，介绍系统的功能。'.repeat(50)}\n\n`.repeat(100),
  'a picture in the text': `![Plot](data:image/png;base64,${`iVBORw0KGgo+AAAA/${'NSUhEUgA'.repeat(6)}`.repeat(3000)})`,
  'a long file in a fence': `Here it is:\n\n\`\`\`json\n${'{ "a": [1, 2, "[b"], "c_d": "https://a.example/" },\n'.repeat(4900)}\`\`\`\n`,
  'a long table in a fence': `\`\`\`\n| Name | Size |\n|---|---|\n${'| a_b.c | 12 |\n'.repeat(4900)}\`\`\`\n`,
  'a list of links': '- [`src/a_b.ts`](https://a.example/src/a_b.ts), **new** [1]\n'.repeat(3000),
  'a log': '2026-12-24 08:28:13 [INFO] app.name: GET /v1/a took 12 ms (ok)\n'.repeat(250),
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
beforeEach(() => {
  broken.text = null;
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
});

describe('Markdown that nests too deeply or holds too much to render', () => {
  it.each(Object.entries({ ...DEEP, ...COSTLY }))('shows %s as written', (_name, text) => {
    const { container } = render(<Markdown text={text} />);
    expect(container.querySelector('pre')?.textContent).toBe(text);
  });

  it.each([
    ['deep', DEEP['bullets on one line']],
    ['costly', COSTLY['brackets that close nothing']],
  ])('shows %s text as written in a workspace document and in an answer', (_kind, text) => {
    const document = render(
      <WorkspaceMarkdown jobId="job" path="README.md" text={text} onOpenFile={vi.fn()} />,
    );
    expect(document.container.querySelector('pre')?.textContent).toBe(text);

    const answer = render(<Markdown text="**Done**" />);
    answer.rerender(<Markdown text={`**Done**\n\n${text}`} />);
    expect(answer.container.querySelector('pre')?.textContent).toBe(`**Done**\n\n${text}`);
  });

  it('does not check an answer again for each piece once it is over a limit', () => {
    const costly = COSTLY['brackets that close nothing'];
    const { container, rerender } = render(<Markdown text={costly} />);
    rerender(<Markdown text={`${costly} b`} />);
    vi.mocked(costsTooMuch).mockClear();
    rerender(<Markdown text={`${costly} b\n\n**c**`} />);
    expect(container.querySelector('pre')?.textContent).toBe(`${costly} b\n\n**c**`);
    expect(costsTooMuch).not.toHaveBeenCalled();

    rerender(<Markdown text="**Another**" />);
    expect(screen.getByText('Another').tagName).toBe('STRONG');
  });

  it('checks the end of a growing answer once for each piece', () => {
    const { rerender } = render(<Markdown text="**a**" />);
    rerender(<Markdown text={'**a**\n\nb'} />);
    vi.mocked(costsTooMuch).mockClear();
    rerender(<Markdown text={'**a**\n\nb c'} />);
    expect(screen.getByText('b c').tagName).toBe('P');
    expect(costsTooMuch).toHaveBeenCalledTimes(1);
  });

  it('renders what is long without being deep or costly', () => {
    for (const [name, text] of Object.entries(REALISTIC)) {
      expect.soft(nestsTooDeep(text), name).toBe(false);
      expect.soft(costsTooMuch(text), name).toBe(false);
    }
    // More in one paragraph than is drawn, but nothing that nests.
    expect(nestsTooDeep(MARKS.repeat(500))).toBe(false);
  });
});

describe('Markdown that fails to render', () => {
  it('shows that block as written, keeps the others and recovers once the text changes', () => {
    const { container, rerender } = render(<Markdown text="**First**" />);
    broken.text = 'odd';
    rerender(<Markdown text={'**First**\n\n**odd**'} />);
    expect(screen.getByText('First').tagName).toBe('STRONG');
    expect(container.querySelector('pre')).toHaveTextContent('**odd**');

    broken.text = null;
    rerender(<Markdown text={'**First**\n\n**odd** no more'} />);
    expect(screen.getByText('odd').tagName).toBe('STRONG');
    expect(container.querySelector('pre')).toBeNull();
  });

  it('is shown as written in a document when the parser already fails on its cost', () => {
    broken.text = 'odd';
    const text = `odd ${'a '.repeat(7200)}`;
    const { container } = render(
      <WorkspaceMarkdown jobId="job" path="README.md" text={text} onOpenFile={vi.fn()} />,
    );
    expect(container.querySelector('pre')?.textContent).toBe(text);
  });
});
