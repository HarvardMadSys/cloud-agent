// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import type { AgentJobFileApi } from '@/lib/api/agents';

const reads = vi.hoisted(() => new Set<unknown>());
vi.mock('./WorkspacePdf', () => ({
  WorkspacePdf: ({ read }: { read: unknown }) => {
    reads.add(read);
    return null;
  },
}));

import { FileView } from './WorkspaceFileView';
import { workspaceFile } from '@/test/workspace';

afterEach(() => {
  cleanup();
  reads.clear();
});

it('opens a PDF again only when its bytes may have changed', () => {
  const file = (extra: Partial<AgentJobFileApi>): AgentJobFileApi =>
    workspaceFile({
      path: 'a.pdf',
      content: null,
      content_base64: 'JVBERi0x',
      size: 6,
      binary: true,
      ...extra,
    });
  const view = (extra: Partial<AgentJobFileApi> = {}) => (
    <FileView jobId="job" file={file(extra)} view="preview" onView={vi.fn()} onOpenFile={vi.fn()} />
  );
  const { rerender } = render(view());
  rerender(view());
  expect(reads.size).toBe(1);
  rerender(view({ content_base64: 'JVBERi0y' }));
  expect(reads.size).toBe(2);
  // Past the preview limit there are no bytes to compare.
  const large = { content_base64: null, truncated: true, size: 2_000_000 };
  rerender(view(large));
  rerender(view(large));
  expect(reads.size).toBe(4);
});
