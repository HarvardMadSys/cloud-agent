// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { Blob as NodeBlob } from 'node:buffer';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { downloadAgentJobBaseFile, downloadAgentJobFile, getAgentJobImage } from '@/lib/api/agents';

import { toDiffFileDetails } from '../adapt/diff';
import { changedPicture, DiffImages } from './DiffImages';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  downloadAgentJobBaseFile: vi.fn(),
  downloadAgentJobFile: vi.fn(),
  getAgentJobImage: vi.fn(),
}));

const picture = (patch: string[]) => changedPicture(toDiffFileDetails(patch.join('\n'))[0]);
// jsdom's own cannot be read as text.
const blobOf = (text: string) => new NodeBlob([text]) as unknown as Blob;
const BINARY = 'Binary files a/x and b/x differ';

describe('changedPicture', () => {
  it('has both sides of a changed image, and one of an added or a deleted one', () => {
    const head = 'diff --git a/plot.png b/plot.png';
    expect(picture([head, 'index 1..2 100644', BINARY])).toEqual({
      before: 'plot.png',
      after: 'plot.png',
    });
    expect(picture([head, 'new file mode 100644', BINARY])).toEqual({
      before: null,
      after: 'plot.png',
    });
    expect(picture([head, 'deleted file mode 100644', BINARY])).toEqual({
      before: 'plot.png',
      after: null,
    });
  });

  it('reads a renamed image from where it was, and leaves out one that only moved', () => {
    const moved = ['diff --git a/old.png b/new.png', 'rename from old.png', 'rename to new.png'];
    expect(picture([...moved, BINARY])).toEqual({ before: 'old.png', after: 'new.png' });
    expect(picture(moved)).toBeNull();
  });

  it('is null for a symlink, whose text is where it points', () => {
    const head = 'diff --git a/latest.svg b/latest.svg';
    const lines = ['@@ -1 +1 @@', '-run1.svg', '+run2.svg'];
    expect(picture([head, 'index 1..2 120000', ...lines])).toBeNull();
    expect(picture([head, 'new file mode 120000', 'index 0..2', ...lines])).toBeNull();
    expect(picture([head, 'index 1..2 100644', ...lines])).not.toBeNull();
  });

  it('is null for a file that is no picture', () => {
    expect(picture(['diff --git a/a.bin b/a.bin', 'index 1..2 100644', BINARY])).toBeNull();
  });
});

describe('DiffImages', () => {
  let made = 0;
  beforeEach(() => {
    made = 0;
    URL.createObjectURL = vi.fn(() => `blob:${(made += 1)}`);
    URL.revokeObjectURL = vi.fn();
  });
  afterEach(() => {
    cleanup();
    vi.resetAllMocks();
  });

  const both = { before: 'plot.png', after: 'plot.png' };

  it('reads each side from its own place, and again for another version', async () => {
    const [old, now] = [blobOf('old'), blobOf('new')];
    vi.mocked(downloadAgentJobBaseFile).mockResolvedValue(old);
    vi.mocked(getAgentJobImage).mockResolvedValue(now);
    vi.mocked(URL.createObjectURL).mockImplementation(
      (blob) => `blob:${blob === old ? 'old' : 'new'}-${(made += 1)}`,
    );
    const { rerender, unmount } = render(<DiffImages jobId="job" picture={both} version="1" />);
    const before = await screen.findByRole('img', { name: 'plot.png before the change' });
    expect(before.getAttribute('src')).toMatch(/^blob:old/);
    const after = await screen.findByRole('img', { name: 'plot.png after the change' });
    const first = after.getAttribute('src')!;
    expect(first).toMatch(/^blob:new/);
    rerender(<DiffImages jobId="job" picture={both} version="2" />);
    // The picture that was there stays until the new one is.
    expect(after).toBeInTheDocument();
    await waitFor(() => expect(after).not.toHaveAttribute('src', first));
    expect(URL.revokeObjectURL).toHaveBeenCalledWith(first);
    await waitFor(() => expect(made).toBe(4));
    unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(4);
  });

  it('draws an SVG from a data address, which has no origin to run its scripts in', async () => {
    const source = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>';
    vi.mocked(downloadAgentJobFile).mockResolvedValue(blobOf(source));
    render(<DiffImages jobId="job" picture={{ before: null, after: 'a.svg' }} version="1" />);
    const image = await screen.findByRole('img', { name: 'a.svg after the change' });
    expect(image).toHaveAttribute('sandbox', '');
    expect(image.getAttribute('srcdoc')).toMatch(/<img alt="" src="data:image\/svg\+xml/);
    expect(screen.queryByText('Before')).not.toBeInTheDocument();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it('says when a side cannot be read or decoded, and reads it again', async () => {
    vi.mocked(downloadAgentJobBaseFile).mockRejectedValueOnce(new Error('gone'));
    vi.mocked(downloadAgentJobBaseFile).mockResolvedValue(blobOf('old'));
    render(<DiffImages jobId="job" picture={{ before: 'plot.png', after: null }} version="1" />);
    const name = 'Retry plot.png before the change';
    fireEvent.click(await screen.findByRole('button', { name }));
    fireEvent.error(await screen.findByRole('img', { name: 'plot.png before the change' }));
    expect(screen.getByText('This image could not be shown.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name }));
    expect(await screen.findByRole('img')).toBeInTheDocument();
  });

  it('says when a side holds no drawing, whatever its name', async () => {
    vi.mocked(downloadAgentJobFile).mockResolvedValue(blobOf('<svg width="9"/>'));
    render(<DiffImages jobId="job" picture={{ before: null, after: 'a.svg' }} version="1" />);
    expect(await screen.findByText('This image could not be shown.')).toBeInTheDocument();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });

  it('says that an image is in Git LFS, where reading it again would not help', async () => {
    const pointer = 'version https://git-lfs.github.com/spec/v1\noid sha256:1\nsize 9\n';
    vi.mocked(downloadAgentJobBaseFile).mockResolvedValue(blobOf(pointer));
    render(<DiffImages jobId="job" picture={{ before: 'plot.png', after: null }} version="1" />);
    expect(await screen.findByText(/stored in Git LFS/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('says that a drawing is too complex, where reading it again would not help', async () => {
    const parts = `<g id="a">${'<g/>'.repeat(1000)}</g>${'<use href="#a"/>'.repeat(60)}`;
    const source = `<svg xmlns="http://www.w3.org/2000/svg">${parts}</svg>`;
    vi.mocked(downloadAgentJobFile).mockResolvedValue(blobOf(source));
    render(<DiffImages jobId="job" picture={{ before: null, after: 'a.svg' }} version="1" />);
    expect(await screen.findByText(/too complex to show here/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
