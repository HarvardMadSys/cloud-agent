// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { WorkspaceMarkdown } from '@/components/features/agents/workspace/WorkspaceMarkdown';

import { Markdown } from './Markdown';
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

const steps = (depth: number, indent: string) =>
  Array.from({ length: depth }, (_, level) => `${indent.repeat(level)}- step`).join('\n');

const DEEP: Record<string, string> = {
  'bullets on one line': `${'- '.repeat(3000)}x`,
  'numbers on one line': `${'1. '.repeat(3000)}x`,
  'quote marks on one line': `${'>'.repeat(5000)} x`,
  'quoted lists': `${'> - '.repeat(3000)}x`,
  'lists indented line by line': steps(400, '  '),
  'lists indented with tabs': steps(400, '\t'),
  'quoted lists indented line by line': steps(400, '  ').replace(/^/gm, '> '),
  'nested emphasis': `${'*a **b '.repeat(2000)}c${' d** e*'.repeat(2000)}`,
  'one run of stars': `${'*'.repeat(5000)}x${'*'.repeat(5000)}`,
  'nested strikethrough': `${'~a ~~b '.repeat(2000)}c${' d~~ e~'.repeat(2000)}`,
  'nested images': `${'!['.repeat(2000)}x${'](u)'.repeat(2000)}`,
};

const REALISTIC: Record<string, string> = {
  'a long flat list': '- item\n'.repeat(5000),
  'a list as deep as they get': steps(12, '    '),
  'a line across the page': `${'- '.repeat(120)}-\n> quoted\n\n${'* '.repeat(120)}\n`,
  'a drawn separator': `\`\`\`\n${'>'.repeat(200)}\n${'*'.repeat(200)}\n\`\`\``,
  'many marks in one paragraph': 'a **b** _c_ [d](u) ~~e~~ snake_case_name '.repeat(500),
  'marks without another half': 'char *name;\nint *_count[\n'.repeat(500),
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
beforeEach(() => {
  broken.text = null;
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
});

describe('Markdown that nests too deeply to render', () => {
  it.each(Object.keys(DEEP))('shows %s as written', (name) => {
    const { container } = render(<Markdown text={DEEP[name]} />);
    expect(container.querySelector('pre')?.textContent).toBe(DEEP[name]);
  });

  it('shows it as written in a workspace document and in an answer being written', () => {
    const text = DEEP['bullets on one line'];
    const document = render(
      <WorkspaceMarkdown jobId="job" path="README.md" text={text} onOpenFile={vi.fn()} />,
    );
    expect(document.container.querySelector('pre')?.textContent).toBe(text);

    const answer = render(<Markdown text="**Done**" />);
    answer.rerender(<Markdown text={`**Done**\n\n${text}`} />);
    expect(answer.container.querySelector('pre')?.textContent).toBe(`**Done**\n\n${text}`);
  });

  it('renders what is long without being deep', () => {
    for (const name of Object.keys(REALISTIC)) {
      expect.soft(nestsTooDeep(REALISTIC[name]), name).toBe(false);
    }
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
});
