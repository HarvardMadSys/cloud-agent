// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentDiffFile } from '../types';
import { workspaceFile } from '@/test/workspace';

vi.mock('@/lib/api/agents', () => ({
  getAgentJobFiles: vi.fn(),
}));

const DIFF_FILE = (path: string): AgentDiffFile => ({
  path,
  add: 3,
  del: 0,
  lines: [],
});

const SIMPLE_NOTEBOOK = JSON.stringify({
  nbformat: 4,
  nbformat_minor: 5,
  metadata: { kernelspec: { language: 'python' } },
  cells: [{ cell_type: 'markdown', source: ['# Notebook title'], metadata: {} }],
});

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

beforeEach(() => {
  vi.resetModules();
});

afterEach(() => {
  cleanup();
  vi.doUnmock('./WorkspaceMarkdown');
  vi.doUnmock('./WorkspaceNotebook');
  vi.clearAllMocks();
});

describe('ChangedFilePreview lazy viewer height', () => {
  it('keeps the reserved fixed height until a lazy Markdown viewer chunk arrives', async () => {
    const markdownGate = deferred();
    vi.doMock('./WorkspaceMarkdown', async (importOriginal) => {
      await markdownGate.promise;
      return importOriginal();
    });
    // What the gate lets through: loaded here, so that no wait below includes it.
    await vi.importActual('./WorkspaceMarkdown');
    await import('@/lib/i18n/dictionaries/taskPage');
    await import('@/lib/i18n/dictionaries/workspacePanes');
    const { getAgentJobFiles } = await import('@/lib/api/agents');
    vi.mocked(getAgentJobFiles).mockResolvedValue(
      workspaceFile({ path: 'README.md', content: '# Hello world\n' }),
    );
    const { ChangedFilePreview } = await import('./ChangedFilePreview');

    render(<ChangedFilePreview jobId="job-1" file={DIFF_FILE('README.md')} active version="1" />);
    const region = screen.getByRole('region', { name: 'Preview of README.md' });
    expect(region).toHaveClass('h-[min(28rem,60vh)]');

    // File data has arrived (controls are shown), but the Markdown chunk is still pending.
    await screen.findByRole('button', { name: 'Source' });
    expect(region).toHaveClass('h-[min(28rem,60vh)]');
    expect(region).not.toHaveClass('max-h-[min(28rem,60vh)]');

    markdownGate.resolve();
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Hello world' }),
    ).toBeInTheDocument();
    expect(region).toHaveClass('max-h-[min(28rem,60vh)]');
    expect(region).not.toHaveClass('h-[min(28rem,60vh)]');
  });

  it('keeps the reserved fixed height until a lazy Notebook viewer chunk arrives, and releases it in Source view', async () => {
    const notebookGate = deferred();
    vi.doMock('./WorkspaceNotebook', async (importOriginal) => {
      await notebookGate.promise;
      return importOriginal();
    });
    // What the gate lets through: loaded here, so that no wait below includes it.
    await vi.importActual('./WorkspaceNotebook');
    await import('@/lib/i18n/dictionaries/taskPage');
    await import('@/lib/i18n/dictionaries/workspacePanes');
    const { getAgentJobFiles } = await import('@/lib/api/agents');
    vi.mocked(getAgentJobFiles).mockResolvedValue(
      workspaceFile({ path: 'analysis.ipynb', content: SIMPLE_NOTEBOOK }),
    );
    const { ChangedFilePreview } = await import('./ChangedFilePreview');

    render(
      <ChangedFilePreview jobId="job-1" file={DIFF_FILE('analysis.ipynb')} active version="1" />,
    );
    const region = screen.getByRole('region', { name: 'Preview of analysis.ipynb' });

    const sourceButton = await screen.findByRole('button', { name: 'Source' });
    expect(region).toHaveClass('h-[min(28rem,60vh)]');
    expect(region).not.toHaveClass('max-h-[min(28rem,60vh)]');

    // Source view renders synchronously without waiting for the notebook chunk.
    fireEvent.click(sourceButton);
    expect(region).toHaveClass('max-h-[min(28rem,60vh)]');
    expect(region).not.toHaveClass('h-[min(28rem,60vh)]');

    // Switching back to Preview restores reserved height until the notebook chunk resolves.
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(region).toHaveClass('h-[min(28rem,60vh)]');

    notebookGate.resolve();
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 1, name: 'Notebook title' })).toBeInTheDocument(),
    );
    expect(region).toHaveClass('max-h-[min(28rem,60vh)]');
    expect(region).not.toHaveClass('h-[min(28rem,60vh)]');
  });
});
