// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { Markdown } from './Markdown';

afterEach(cleanup);

describe('Markdown', () => {
  it('renders markdown as HTML rather than literal text', () => {
    render(
      <Markdown
        text={'Get a **key** from the [dashboard](https://x.test).\n\n1. one\n2. two\n3. three'}
      />,
    );

    expect(screen.getByText('key').tagName).toBe('STRONG');
    expect(screen.queryByText(/\*\*key\*\*/)).toBeNull();

    const link = screen.getByRole('link', { name: 'dashboard' });
    expect(link).toHaveAttribute('href', 'https://x.test');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', expect.stringContaining('noopener'));

    expect(screen.getAllByRole('listitem')).toHaveLength(3);
  });

  it('renders inline code and fenced code blocks', () => {
    const { container } = render(
      <Markdown text={'run `npm test` first\n\n```bash\necho hi\n```'} />,
    );
    expect(container.querySelector('code')).not.toBeNull();
    expect(container.querySelector('pre')).not.toBeNull();
    expect(screen.getByText('npm test').tagName).toBe('CODE');
  });

  it('styles an unlabelled fence as a block, not as inline code', () => {
    const { container } = render(
      <Markdown
        text={'see `README.md`\n\n```\nbrowser ──▶ apps/frontend/\n   ▼\napps/backend/\n```'}
      />,
    );
    const inline = screen.getByText('README.md');
    const block = container.querySelector('pre > code');
    expect(block).not.toBeNull();
    expect(inline.className).toContain('bg-foreground/[0.08]');
    expect(block!.className).not.toContain('bg-foreground/[0.08]');
    expect(block!.textContent).toBe('browser ──▶ apps/frontend/\n   ▼\napps/backend/');
  });

  it('draws every heading level as a heading, below the page and in order', () => {
    render(
      <Markdown
        text={[1, 2, 3, 4, 5, 6].map((level) => `${'#'.repeat(level)} Level ${level}`).join('\n\n')}
      />,
    );
    // `####` and deeper had no element of their own and drew as body text.
    // The page's own headings come first, so `#` is an h3 and the rest follow
    // it down; only the two ends share a level.
    const levels = [3, 3, 4, 5, 6, 6];
    for (const [index, level] of levels.entries()) {
      const heading = screen.getByRole('heading', { name: `Level ${index + 1}` });
      expect(heading.tagName).toBe(`H${level}`);
      expect(heading.className).toContain('font-semibold');
    }
    const sizes = [1, 2, 3, 4, 5, 6].map(
      (level) => /text-\[([\d.]+)em\]/.exec(screen.getByText(`Level ${level}`).className)?.[1],
    );
    expect(sizes).toEqual(['1.35', '1.2', '1.1', '1', '0.9', '0.9']);
  });

  it('keeps the alignment a table column asks for, at the width its columns need', () => {
    const { container } = render(
      <Markdown text={'| File | Lines |\n|:--|--:|\n| `csv.ts` | 48 |\n| `csv.test.ts` | 120 |'} />,
    );
    const table = container.querySelector('table')!;
    expect(table).not.toHaveClass('w-full');
    expect(screen.getByRole('columnheader', { name: 'Lines' })).toHaveStyle({
      textAlign: 'right',
    });
    expect(screen.getByRole('cell', { name: '120' })).toHaveStyle({ textAlign: 'right' });
    expect(screen.getByRole('cell', { name: 'csv.test.ts' })).toHaveStyle({ textAlign: 'left' });
  });

  it('lets the text of each block decide its direction, and what a block holds follow it', () => {
    const { container } = render(
      <Markdown
        text={
          '# عنوان\n\nفقرة `npm test` (123).\n\n- بند\n\n  فقرة\n\n  ```\n  code\n  ```\n\n1. واحد\n\n' +
          '> اقتباس\n\n| ملف |\n|--|\n| اسم |'
        }
      />,
    );
    const auto = [...container.querySelectorAll('[dir="auto"]')].map((block) => block.tagName);
    expect(auto).toEqual(['H3', 'P', 'UL', 'OL', 'BLOCKQUOTE', 'DIV']);
    // `dir="auto"` does not count the letters of an element that has a direction of its own.
    const code = [...container.querySelectorAll('[dir="ltr"]')].map((block) => block.tagName);
    expect(code).toEqual(['CODE', 'PRE']);
  });

  it('names the checkbox of a task, which stands for its bullet', () => {
    render(<Markdown text={'- [ ] Write it\n- [x] Test it\n- Plain\n\n1. [x] Numbered'} />);
    const boxes = screen.getAllByRole('checkbox', { name: 'Done' });
    expect(boxes.map((box) => (box as HTMLInputElement).checked)).toEqual([false, true, true]);
    for (const box of boxes) expect(box).toBeDisabled();
    const [open, done, plain] = screen.getAllByRole('listitem');
    expect(open).toHaveClass('[ul>&]:list-none');
    expect(done).toHaveClass('[ul>&]:list-none');
    expect(plain).not.toHaveClass('[ul>&]:list-none');
  });

  it('colours the keywords of a fence that names its language', () => {
    const { container } = render(
      <Markdown text={'```python\ndef go(x):\n    return "ok"  # done\n```'} />,
    );
    const block = container.querySelector('pre > code')!;
    const spans = [...block.querySelectorAll('span')].map((span) => span.textContent);
    expect(spans).toEqual(expect.arrayContaining(['def', 'return', '"ok"', '# done']));
    expect(block.textContent).toBe('def go(x):\n    return "ok"  # done');
  });
});
