// @vitest-environment jsdom

import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobFileEntryApi } from '@/lib/api/agents';

import type { WorkspaceDirectory } from './useWorkspaceFiles';
import { TreeLevel } from './WorkspaceFileTree';
import { workspaceEntry } from '@/test/workspace';

afterEach(cleanup);

const folder = (
  entries: AgentJobFileEntryApi[] | null,
  overrides: Partial<WorkspaceDirectory> = {},
): WorkspaceDirectory => ({ entries, loading: false, error: null, ...overrides });

const file = (path: string, overrides: Partial<AgentJobFileEntryApi> = {}): AgentJobFileEntryApi =>
  workspaceEntry({ path, ...overrides });

const directory = (path: string): AgentJobFileEntryApi => file(path, { kind: 'directory' });

function renderTree({
  path = '',
  depth = 0,
  directories,
  expanded = {},
  selected = null,
}: {
  path?: string;
  depth?: number;
  directories: Record<string, WorkspaceDirectory>;
  expanded?: Record<string, boolean>;
  selected?: string | null;
}) {
  const handlers = { onToggle: vi.fn(), onRetry: vi.fn(), onOpen: vi.fn() };
  const view = render(
    <TreeLevel
      path={path}
      depth={depth}
      directories={directories}
      expanded={expanded}
      selected={selected}
      {...handlers}
    />,
  );
  return { ...view, ...handlers };
}

describe('TreeLevel', () => {
  it('shows a failed folder with a retry for that folder', () => {
    const { onRetry } = renderTree({
      path: 'src',
      depth: 1,
      directories: { src: folder(null, { error: 'Folder could not be read.' }) },
    });

    expect(screen.getByRole('alert')).toHaveTextContent('Folder could not be read.');
    const retry = screen.getByRole('button', { name: 'Retry loading folder src' });
    expect(retry).toHaveTextContent('Retry');
    expect(screen.getByRole('alert').parentElement).toHaveStyle({ paddingLeft: '1.375rem' });
    fireEvent.click(retry);
    expect(onRetry).toHaveBeenCalledWith('src');
  });

  it('names the top folder / in its retry', () => {
    renderTree({ directories: { '': folder([], { error: 'Workspace unavailable.' }) } });

    expect(screen.getByRole('button', { name: 'Retry loading folder /' })).toBeInTheDocument();
  });

  it('says a folder is loading until its entries arrive', () => {
    renderTree({ directories: { '': folder(null, { loading: true }) } });

    expect(screen.getByText('Loading…')).toHaveStyle({ paddingLeft: '0.5rem' });
  });

  it('draws nothing for a folder that is neither read nor loading', () => {
    const { container } = renderTree({ directories: {} });

    expect(container).toBeEmptyDOMElement();
  });

  it('calls an empty folder empty', () => {
    renderTree({ directories: { '': folder([]) } });

    expect(screen.getByText('This folder is empty.')).toBeInTheDocument();
  });

  it('does not call a folder empty when its listing left every entry out', () => {
    renderTree({ directories: { '': folder([], { truncated: true }) } });

    expect(screen.getByText('Some entries in this folder are not listed.')).toBeInTheDocument();
    expect(screen.queryByText('This folder is empty.')).not.toBeInTheDocument();
  });

  it('lists folders before files, each alphabetical, and notes a partial listing last', () => {
    const { container } = renderTree({
      directories: {
        '': folder([file('b.ts'), directory('zeta'), file('a.md'), directory('alpha')], {
          truncated: true,
        }),
      },
    });

    expect(
      screen.getAllByRole('button').map((button) => button.getAttribute('aria-label')),
    ).toEqual(['alpha', 'zeta', 'a.md', 'b.ts']);
    expect(container.lastElementChild).toHaveTextContent(
      'Some entries in this folder are not listed.',
    );
  });

  it('toggles a folder and opens a file', () => {
    const { onToggle, onOpen } = renderTree({
      directories: { '': folder([directory('src'), file('notes.txt')]) },
    });

    const folderRow = screen.getByRole('button', { name: 'src' });
    expect(folderRow).toHaveAttribute('aria-expanded', 'false');
    expect(folderRow).not.toHaveAttribute('data-workspace-file');
    fireEvent.click(folderRow);
    expect(onToggle).toHaveBeenCalledWith('src');
    expect(onOpen).not.toHaveBeenCalled();

    const fileRow = screen.getByRole('button', { name: 'notes.txt' });
    expect(fileRow).not.toHaveAttribute('aria-expanded');
    expect(fileRow).toHaveAttribute('data-workspace-file', 'notes.txt');
    fireEvent.click(fileRow);
    expect(onOpen).toHaveBeenCalledWith('notes.txt');
  });

  it('marks the selected file and each changed entry', () => {
    renderTree({
      directories: {
        '': folder([
          file('added.ts', { status: 'added' }),
          file('plain.ts'),
          file('removed.ts', { status: 'deleted' }),
        ]),
      },
      selected: 'plain.ts',
    });

    expect(screen.getByRole('button', { name: 'plain.ts' })).toHaveAttribute(
      'aria-current',
      'true',
    );
    expect(screen.getByRole('button', { name: 'added.ts' })).not.toHaveAttribute('aria-current');
    expect(screen.getByTitle('added')).toHaveTextContent('a');
    expect(screen.getByTitle('added')).toHaveClass('text-status-success');
    expect(screen.getByTitle('deleted')).toHaveTextContent('d');
    expect(screen.queryByTitle('modified')).not.toBeInTheDocument();
  });

  it('shows an open folder one level deeper, beneath its row', () => {
    renderTree({
      directories: {
        '': folder([directory('src'), file('z.txt')]),
        src: folder([file('src/main.ts')]),
      },
      expanded: { src: true },
    });

    expect(screen.getByRole('button', { name: 'src' })).toHaveAttribute('aria-expanded', 'true');
    const child = screen.getByRole('button', { name: 'src/main.ts' });
    expect(child).toHaveStyle({ paddingLeft: '1.375rem' });
    expect(
      screen.getAllByRole('button').map((button) => button.getAttribute('aria-label')),
    ).toEqual(['src', 'src/main.ts', 'z.txt']);
  });
});
