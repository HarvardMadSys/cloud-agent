// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/agents', () => ({ getAgentJobImage: vi.fn() }));

import { parseNotebook } from './notebook';
import { WorkspaceNotebook } from './WorkspaceNotebook';

const { scrollIntoView } = Element.prototype;
afterEach(() => {
  cleanup();
  Element.prototype.scrollIntoView = scrollIntoView;
});

const openFile = vi.fn();
const show = (cells: unknown[]) =>
  render(
    <WorkspaceNotebook
      jobId="job-1"
      path="work/a.ipynb"
      notebook={parseNotebook(JSON.stringify({ nbformat: 4, cells }))!}
      onOpenFile={openFile}
    />,
  );

describe('a notebook', () => {
  it('shows code, its number and its outputs, and runs none of them', () => {
    const { container } = show([
      {
        cell_type: 'code',
        source: 'import os',
        execution_count: 4,
        outputs: [
          { output_type: 'stream', name: 'stdout', text: 'a  b' },
          { output_type: 'display_data', data: { 'image/png': 'aGk=' } },
          { output_type: 'display_data', data: { 'text/html': '<script>alert(1)</script>' } },
          { output_type: 'error', ename: 'E', evalue: '', traceback: ['Traceback'] },
        ],
      },
    ]);
    expect(screen.getByRole('group', { name: 'Code' })).toHaveTextContent('import os');
    expect(screen.getByText('import')).toHaveClass('text-hue-plum');
    expect(container).toHaveTextContent('[4]');
    expect(screen.getByRole('group', { name: 'Output' })).toHaveTextContent('a b');
    expect(screen.getByRole('img', { name: 'Output image' })).toHaveAttribute(
      'src',
      'data:image/png;base64,aGk=',
    );
    expect(screen.getByText('HTML output, not shown')).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Error output' })).toHaveTextContent('Traceback');
    expect(container.querySelector('script')).toBeNull();
  });

  it('shows the text saved beside a drawing whose references draw too much', () => {
    const parts = `<g id="a">${'<g/>'.repeat(1000)}</g>${'<use href="#a"/>'.repeat(60)}`;
    const data = {
      'image/svg+xml': `<svg xmlns="http://www.w3.org/2000/svg">${parts}</svg>`,
      'text/plain': '<Figure size 640x480>',
    };
    show([{ cell_type: 'code', source: 'x', outputs: [{ output_type: 'display_data', data }] }]);
    expect(screen.getByText('<Figure size 640x480>')).toBeInTheDocument();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });

  it('gives the frame of a drawing the height of the drawing', () => {
    const drawing = (attributes: string) => ({
      output_type: 'display_data',
      data: {
        'image/svg+xml': `<svg xmlns="http://www.w3.org/2000/svg"${attributes}><g/></svg>`,
      },
    });
    const outputs = [drawing(' width="40pt" id="a" height="30" stroke-width="2"'), drawing('')];
    const { container } = show([{ cell_type: 'code', source: 'x', outputs }]);
    const frames = screen.getAllByRole('img', { name: 'Output image' });
    expect(frames.map((frame) => frame.getAttribute('sandbox'))).toEqual(['', '']);
    const sizes = [...container.querySelectorAll('img')].map((image) =>
      decodeURIComponent(image.src.slice(image.src.indexOf(',') + 1)),
    );
    expect(sizes).toEqual([
      '<svg xmlns="http://www.w3.org/2000/svg" width="40pt" height="30"/>',
      '<svg xmlns="http://www.w3.org/2000/svg"/>',
    ]);
  });

  it('says so in place of an output that is no drawing', () => {
    const data = { 'image/svg+xml': '<svg>' };
    show([{ cell_type: 'code', source: 'x', outputs: [{ output_type: 'display_data', data }] }]);
    expect(screen.getByText('This image could not be decoded.')).toBeInTheDocument();
  });

  it('follows a link to a heading in another cell and to a file beside it', () => {
    const scrolled: Element[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this);
    };
    show([
      { cell_type: 'markdown', source: '[go](#The-Result) and [data](rows.csv)' },
      { cell_type: 'markdown', source: '## The Result' },
    ]);
    fireEvent.click(screen.getByRole('link', { name: 'go' }));
    expect(scrolled).toEqual([screen.getByRole('heading', { name: 'The Result' })]);
    fireEvent.click(screen.getByRole('button', { name: 'data' }));
    expect(openFile).toHaveBeenCalledWith('work/rows.csv');
  });

  it('shows a pasted picture, and only from its own cell', () => {
    const attachments = { 'my shot.png': { 'image/png': 'aGk=' } };
    show([
      { cell_type: 'markdown', source: '![shot](attachment:my%20shot.png)', attachments },
      { cell_type: 'markdown', source: '![other](attachment:my%20shot.png)' },
    ]);
    expect(screen.getAllByRole('img')).toHaveLength(1);
    expect(screen.getByRole('img', { name: 'shot' })).toHaveAttribute(
      'src',
      'data:image/png;base64,aGk=',
    );
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('leads a footnote to the note in its own cell', () => {
    const scrolled: Element[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this);
    };
    const cell = (note: string) => ({ cell_type: 'markdown', source: `A[^1]\n\n[^1]: ${note}` });
    show([cell('first'), cell('second')]);
    fireEvent.click(screen.getAllByRole('link', { name: '1' })[1]);
    expect(scrolled).toHaveLength(1);
    expect(scrolled[0]).toHaveTextContent('second');
  });

  // Nearly what one text may hold, and quick to draw.
  const long = '**word** '.repeat(1380);
  const markdown = (source: string) => ({ cell_type: 'markdown', source });
  const printed = (text: string) => ({
    cell_type: 'code',
    source: '',
    outputs: [{ output_type: 'display_data', data: { 'text/markdown': text } }],
  });

  it('draws the Markdown of three texts at their limit', () => {
    const { container } = show([markdown(long), printed(long), markdown(long)]);
    expect(container.querySelectorAll('strong')).toHaveLength(3 * 1380);
  });

  it('shows the largest Markdown as written when all of it is too much to draw', () => {
    const cells = [markdown(long), printed(long), markdown(long), markdown(long)];
    const { container } = show([markdown('# Title'), ...cells, printed('A **note**')]);
    expect(screen.getByRole('heading', { name: 'Title' })).toBeInTheDocument();
    expect(screen.getByText('note').tagName).toBe('STRONG');
    expect(container.querySelectorAll('strong')).toHaveLength(1);
    expect(screen.getAllByText(long.trim())).toHaveLength(4);
    expect(screen.getByRole('group', { name: 'Output' })).toHaveTextContent(long.trim());
  });

  it('draws the other Markdown beside one text that is too much by itself', () => {
    const titles = Array.from({ length: 10 }, () => markdown('# Title'));
    const { container } = show([
      markdown(long.repeat(2)),
      ...titles,
      markdown(long),
      printed(long),
    ]);
    expect(screen.getByText(long.repeat(2).trim())).toBeInTheDocument();
    expect(container.querySelectorAll('strong')).toHaveLength(2 * 1380);
  });

  it('draws a large course that is full of formulas', () => {
    const formula = String.raw`$\hat{\beta}_{t+1} = (X_t^\top X_t + \lambda I)^{-1} X_t^\top y_t$`;
    const paragraph = `We estimate the state from the data as ${formula} `.repeat(6);
    const step = ['### A step', paragraph, paragraph, paragraph, `$$\n${formula}\n$$`].join('\n\n');
    const cells = Array.from({ length: 200 }, () => markdown(step));
    expect(JSON.stringify(cells).length).toBeGreaterThan(400 * 1024);
    const { container } = show(cells);
    expect(container.querySelectorAll('h3')).toHaveLength(200);
  });

  it('draws the outputs and the lines of one cell in parts', () => {
    const output = { output_type: 'display_data', data: { 'text/plain': 'out' } };
    show([
      {
        cell_type: 'code',
        source: Array.from({ length: 4001 }, () => 'line').join('\n'),
        outputs: Array.from({ length: 21 }, () => output),
      },
    ]);
    expect(screen.getAllByText('line')).toHaveLength(4000);
    expect(screen.getByText('Preview limited to the first 4,000 lines.')).toBeInTheDocument();
    expect(screen.getAllByText('out')).toHaveLength(20);
    fireEvent.click(screen.getByRole('button', { name: 'Show 1 more output' }));
    expect(screen.getAllByText('out')).toHaveLength(21);
  });

  it('draws a long one in parts, and says when there is nothing in it', () => {
    show(Array.from({ length: 201 }, () => ({ cell_type: 'raw', source: 'cell' })));
    expect(screen.getAllByText('cell')).toHaveLength(200);
    fireEvent.click(screen.getByRole('button', { name: 'Show 1 more cell' }));
    expect(screen.getAllByText('cell')).toHaveLength(201);
    cleanup();
    show([]);
    expect(screen.getByText('This notebook has no cells.')).toBeInTheDocument();
  });
});
