// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DeferredChangedFilePreview } from './DeferredChangedFilePreview';

const code = vi.hoisted(() => {
  let arrive!: () => void;
  const arrived = new Promise<void>((resolve) => {
    arrive = resolve;
  });
  return { arrive, arrived };
});

vi.mock('./ChangedFilePreview', async () => {
  await code.arrived;
  return { ChangedFilePreview: ({ file }: { file: { path: string } }) => <p>{file.path}</p> };
});

afterEach(cleanup);

it('waits as a preview that reads its file does, at the same height, then shows the preview', async () => {
  const file = { path: 'notes.md', add: 1, del: 0, lines: [] };
  render(<DeferredChangedFilePreview jobId="job" file={file} active version="1" />);
  const waiting = screen.getByText('Loading file…');
  expect(waiting.parentElement).toHaveClass('h-[min(28rem,60vh)]');

  await act(async () => code.arrive());
  expect(await screen.findByText('notes.md')).toBeInTheDocument();
  expect(waiting).not.toBeInTheDocument();
});
