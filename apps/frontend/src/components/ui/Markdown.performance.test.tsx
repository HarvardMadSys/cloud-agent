// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const parseMarkdown = vi.hoisted(() => vi.fn());
vi.mock('react-markdown', async (importOriginal) => {
  const original = await importOriginal<typeof import('react-markdown')>();
  return {
    ...original,
    default: (props: Parameters<typeof original.default>[0]) => {
      parseMarkdown(props.children);
      return original.default(props);
    },
  };
});

import { Markdown, WorkspaceLinkProvider } from './Markdown';

afterEach(cleanup);
beforeEach(() => parseMarkdown.mockClear());

describe('Markdown rendering work', () => {
  it('parses settled messages once while the surrounding composer updates', () => {
    function Conversation({ draft }: { draft: string }) {
      return (
        <>
          {Array.from({ length: 20 }, (_, index) => (
            <Markdown key={index} text={`Reply ${index}: **complete**`} />
          ))}
          <textarea aria-label="Draft" value={draft} readOnly />
        </>
      );
    }
    const { rerender } = render(<Conversation draft="" />);
    expect(parseMarkdown).toHaveBeenCalledTimes(20);
    for (const draft of ['h', 'he', 'hel', 'hell', 'hello']) {
      rerender(<Conversation draft={draft} />);
    }
    expect(screen.getByRole('textbox', { name: 'Draft' })).toHaveValue('hello');
    expect(screen.getAllByText('complete')).toHaveLength(20);
    expect(parseMarkdown).toHaveBeenCalledTimes(20);
  });

  it('renders new streamed text immediately', () => {
    const { rerender } = render(<Markdown text="First token" />);
    rerender(<Markdown text="First token and **more**" />);
    expect(screen.getByText('more').tagName).toBe('STRONG');
    expect(parseMarkdown).toHaveBeenCalledTimes(2);
  });

  it('uses the current workspace action without reparsing unchanged text', () => {
    const first = vi.fn();
    const latest = vi.fn();
    const text = '[File](file:///workspace/src/app.ts)';
    const { rerender } = render(
      <WorkspaceLinkProvider onOpenFile={first}>
        <Markdown text={text} />
      </WorkspaceLinkProvider>,
    );
    rerender(
      <WorkspaceLinkProvider onOpenFile={latest}>
        <Markdown text={text} />
      </WorkspaceLinkProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'File' }));
    expect(first).not.toHaveBeenCalled();
    expect(latest).toHaveBeenCalledWith('src/app.ts');
    expect(parseMarkdown).toHaveBeenCalledTimes(1);

    rerender(<Markdown text={text} />);
    expect(screen.queryByRole('button', { name: 'File' })).toBeNull();
    expect(screen.getByText('File').closest('a')).toHaveAttribute('href', '');
    expect(parseMarkdown).toHaveBeenCalledTimes(2);
  });

  it('keeps the elements of a message rendered whole when it starts to grow', () => {
    const text = '## One\n\nFirst paragraph.\n\n## Two\n\nSecond paragraph.\n';
    const { container, rerender } = render(<Markdown text={text} />);
    const [one, two] = container.querySelectorAll('h3');
    rerender(<Markdown text={`${text}\nA third.`} />);
    // What had settled is still the same DOM: a reader's selection in it survives.
    expect(container.querySelectorAll('h3')[0]).toBe(one);
    expect(container.querySelectorAll('h3')[1]).toBe(two);
    expect(screen.getByText('A third.').tagName).toBe('P');
  });

  it('renders only the blocks still being written as an answer streams', () => {
    const answer = Array.from(
      { length: 40 },
      (_, index) =>
        `## Step ${index}\n\nChanged \`file${index}.ts\` so that settled blocks stay parsed.` +
        `\n\n- one\n- two\n\n\`\`\`ts\nexport const step${index} = ${index};\n\`\`\``,
    ).join('\n\n');
    const { container, rerender } = render(<Markdown text={answer.slice(0, 60)} />);
    // The first growth splits what was already there into blocks, once.
    rerender(<Markdown text={answer.slice(0, 120)} />);
    let widest = 0;
    for (let end = 180; end < answer.length + 60; end += 60) {
      parseMarkdown.mockClear();
      rerender(<Markdown text={answer.slice(0, end)} />);
      const rendered = parseMarkdown.mock.calls.reduce(
        (sum, [text]) => sum + String(text).length,
        0,
      );
      widest = Math.max(widest, rendered);
    }
    expect(answer.length).toBeGreaterThan(4000);
    // Each piece renders the block it extends and the one it may have closed,
    // never the answer so far.
    expect(widest).toBeLessThan(400);
    expect(container.querySelectorAll('h3')).toHaveLength(40);
    expect(container.querySelectorAll('pre')).toHaveLength(40);
  });
});
