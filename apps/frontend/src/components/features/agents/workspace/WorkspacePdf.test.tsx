// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const openPdf = vi.hoisted(() => vi.fn());
vi.mock('./pdfLibrary', () => ({ openPdf }));

import { WorkspacePdf } from './WorkspacePdf';

const destroy = vi.fn(async () => {});
const cancel = vi.fn();
const render_ = vi.fn(() => ({ promise: Promise.resolve(), cancel }));
const pdf = (numPages: number) => ({
  numPages,
  getPage: vi.fn(async () => ({
    getViewport: ({ scale }: { scale: number }) => ({ width: 600 * scale, height: 800 * scale }),
    render: render_,
    cleanup: vi.fn(),
  })),
});

beforeEach(() => {
  vi.clearAllMocks();
  // jsdom lays nothing out.
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(424);
  HTMLElement.prototype.scrollTo = vi.fn();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const bytes = async () => new Uint8Array([1]);

describe('a PDF', () => {
  it('fits its pages to the pane, and zooms', async () => {
    openPdf.mockReturnValue({ promise: Promise.resolve(pdf(2)), destroy });
    render(<WorkspacePdf name="a.pdf" read={bytes} />);

    const page = await screen.findByRole('img', { name: 'Page 1' });
    expect(screen.getByRole('img', { name: 'Page 2' })).toBeInTheDocument();
    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument();
    expect(page.parentElement).toHaveStyle({ width: '400px' });
    await waitFor(() => expect(render_).toHaveBeenCalledTimes(2));

    fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }));
    expect(screen.getByText('125%')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Page 1' }).parentElement).toHaveStyle({
      width: '500px',
    });
    for (let press = 0; press < 5; press += 1)
      fireEvent.click(screen.getByRole('button', { name: 'Zoom out' }));
    expect(screen.getByText('50%')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Zoom out' })).toBeDisabled();
  });

  it('closes the document with the pane, and before the next one', async () => {
    openPdf.mockReturnValue({ promise: Promise.resolve(pdf(1)), destroy });
    const { rerender, unmount } = render(<WorkspacePdf name="a.pdf" read={bytes} />);
    await screen.findByRole('img', { name: 'Page 1' });
    rerender(<WorkspacePdf name="b.pdf" read={async () => new Uint8Array([2])} />);
    expect(destroy).toHaveBeenCalledTimes(1);
    await screen.findByRole('img', { name: 'Page 1' });
    unmount();
    expect(destroy).toHaveBeenCalledTimes(2);
  });

  it('says so when it cannot be read or opened', async () => {
    openPdf.mockReturnValue({ promise: Promise.reject(new Error('password')), destroy });
    render(<WorkspacePdf name="a.pdf" read={bytes} />);
    expect(await screen.findByText(/This PDF could not be shown/)).toBeInTheDocument();
    cleanup();
    render(<WorkspacePdf name="a.pdf" read={() => Promise.reject(new Error('gone'))} />);
    expect(await screen.findByText(/This PDF could not be shown/)).toBeInTheDocument();
  });
});
