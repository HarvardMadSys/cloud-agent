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
    expect(screen.getByText('import')).toHaveClass('text-purple-700');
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
