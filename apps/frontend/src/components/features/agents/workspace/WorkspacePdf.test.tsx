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

  it('keeps the document until the next version is open, and closes it with the pane', async () => {
    openPdf.mockReturnValue({ promise: Promise.resolve(pdf(1)), destroy });
    const { rerender, unmount } = render(<WorkspacePdf name="a.pdf" read={bytes} />);
    await screen.findByRole('img', { name: 'Page 1' });
    fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }));
    let answer = (_: Uint8Array) => {};
    const next = new Promise<Uint8Array>((resolve) => {
      answer = resolve;
    });
    const read = () => next;
    rerender(<WorkspacePdf name="a.pdf" read={read} />);
    expect(screen.getByRole('img', { name: 'Page 1' })).toBeInTheDocument();
    expect(destroy).not.toHaveBeenCalled();
    answer(new Uint8Array([2]));
    await waitFor(() => expect(destroy).toHaveBeenCalledTimes(1));
    expect(screen.getByText('125%')).toBeInTheDocument();
    unmount();
    expect(destroy).toHaveBeenCalledTimes(2);
  });

  it('closes a document that opens after the pane is gone', async () => {
    let open = (_: unknown) => {};
    const promise = new Promise((resolve) => {
      open = resolve;
    });
    openPdf.mockReturnValue({ promise, destroy });
    const { unmount } = render(<WorkspacePdf name="a.pdf" read={bytes} />);
    await waitFor(() => expect(openPdf).toHaveBeenCalled());
    unmount();
    open(pdf(1));
    expect(destroy).toHaveBeenCalledTimes(1);
  });

  it('gives a place to some of the pages of a file that claims millions', async () => {
    openPdf.mockReturnValue({ promise: Promise.resolve(pdf(20_000_000)), destroy });
    const { container } = render(<WorkspacePdf name="a.pdf" read={bytes} />);
    await screen.findByText('Page 1 of 20000000');
    const places = () => container.querySelectorAll('[data-pdf-page]').length;
    expect(places()).toBe(100);
    // jsdom puts every page at 0, above a line in the middle of the pane.
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(600);
    fireEvent.scroll(screen.getByRole('region', { name: 'Pages of a.pdf' }));
    expect(places()).toBe(200);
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
