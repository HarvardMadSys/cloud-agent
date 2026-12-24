// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { useState } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AttachmentStrip, groupAttachments } from './AttachmentStrip';
import type { AttachmentEntry } from './useAttachments';

afterEach(() => cleanup());

function entry(overrides: Partial<AttachmentEntry> & { key: string }): AttachmentEntry {
  return { path: 'a.txt', size: 10, status: 'ready', ...overrides };
}

describe('groupAttachments', () => {
  it('shows a folder once rather than once per file inside it', () => {
    const groups = groupAttachments([
      entry({ key: '1', path: 'specs/api.md', size: 100 }),
      entry({ key: '2', path: 'specs/diagrams/flow.svg', size: 200 }),
      entry({ key: '3', path: 'notes.md', size: 50 }),
    ]);
    expect(groups.map((group) => group.label)).toEqual(['specs/', 'notes.md']);
    expect(groups[0]!.members).toHaveLength(2);
    expect(groups[0]!.bytes).toBe(300);
  });

  it('keeps a rejected file out of its folder so its reason stays visible', () => {
    const groups = groupAttachments([
      entry({ key: '1', path: 'specs/api.md' }),
      entry({ key: '2', path: 'specs/huge.bin', status: 'rejected', error: 'over 5 MB' }),
    ]);
    expect(groups.map((group) => group.label)).toEqual(['specs/', 'specs/huge.bin']);
  });

  it('shows the files of a folder rejected for one reason as one chip, removed at once', () => {
    const rejected = (key: number, path: string, error: string) =>
      entry({ key: String(key), path, status: 'rejected', error });
    const many = Array.from({ length: 300 }, (_, key) =>
      rejected(key, `app/${key}.ts`, 'over 50 files'),
    );
    const others = [
      rejected(300, 'app/300.ts', 'empty'),
      rejected(301, 'a.txt', 'over 50 files'),
      rejected(302, 'b.txt', 'over 50 files'),
    ];
    const removed = vi.fn();
    render(<AttachmentStrip entries={[...many, ...others]} onRemove={removed} />);
    expect(screen.getAllByRole('listitem').map((chip) => chip.textContent)).toEqual([
      'app/300 files · over 50 files',
      'app/300.tsempty',
      'a.txtover 50 files',
      'b.txtover 50 files',
    ]);
    fireEvent.click(screen.getByRole('button', { name: 'Remove app/' }));
    expect(removed).toHaveBeenCalledExactlyOnceWith(many.map(({ key }) => key));
  });

  it('preserves the order files were picked in', () => {
    const groups = groupAttachments([
      entry({ key: '1', path: 'b.txt' }),
      entry({ key: '2', path: 'a.txt' }),
    ]);
    expect(groups.map((group) => group.label)).toEqual(['b.txt', 'a.txt']);
  });
});

describe('AttachmentStrip', () => {
  it('counts a folder of one file as one file', () => {
    render(
      <AttachmentStrip entries={[entry({ key: '1', path: 'specs/api.md' })]} onRemove={vi.fn()} />,
    );
    expect(screen.getByText('specs/')).toBeInTheDocument();
    expect(screen.getByText('1 file')).toBeInTheDocument();
  });

  it('renders nothing when nothing is attached', () => {
    const { container } = render(<AttachmentStrip entries={[]} onRemove={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('states why a rejected file was not attached, beside that file', () => {
    render(
      <AttachmentStrip
        entries={[entry({ key: '1', path: 'dump.sql', status: 'rejected', error: 'over 5 MB' })]}
        onRemove={vi.fn()}
      />,
    );
    expect(screen.getByText('dump.sql')).toBeInTheDocument();
    expect(screen.getByText('over 5 MB')).toBeInTheDocument();
  });

  it('shows upload progress and the ready file size without a credential warning', () => {
    const warning = /Do not upload credentials/;
    const { rerender } = render(
      <AttachmentStrip entries={[entry({ key: '1', status: 'uploading' })]} onRemove={vi.fn()} />,
    );
    expect(screen.getByText('a.txt')).toBeInTheDocument();
    expect(screen.getByText('uploading…')).toBeInTheDocument();
    expect(screen.queryByText(warning)).not.toBeInTheDocument();
    rerender(<AttachmentStrip entries={[entry({ key: '1' })]} onRemove={vi.fn()} />);
    expect(screen.getByText('a.txt')).toBeInTheDocument();
    expect(screen.getByText('10 B')).toBeInTheDocument();
    expect(screen.queryByText('uploading…')).not.toBeInTheDocument();
    expect(screen.queryByText(warning)).not.toBeInTheDocument();
  });

  it('draws pictures as one row and file chips as another, in their own order', () => {
    render(
      <AttachmentStrip
        entries={[
          entry({ key: '1', path: 'one.png', previewUrl: 'blob:1' }),
          entry({ key: '2', path: 'notes.md' }),
          entry({ key: '3', path: 'two.png', previewUrl: 'blob:2' }),
          entry({ key: '4', path: 'broken.png', previewUrl: 'blob:broken' }),
        ]}
        onRemove={vi.fn()}
      />,
    );
    fireEvent.error(screen.getByRole('img', { name: 'broken.png' }));
    const [pictures, files] = screen.getAllByRole('list');
    expect(
      within(pictures!)
        .getAllByRole('img')
        .map((image) => image.getAttribute('alt')),
    ).toEqual(['one.png', 'two.png']);
    expect(screen.getByRole('img', { name: 'one.png' })).toHaveAttribute('src', 'blob:1');
    expect(screen.queryByText('one.png')).not.toBeInTheDocument();
    expect(within(files!).getByText('notes.md')).toBeInTheDocument();
    expect(within(files!).getByText('broken.png')).toBeInTheDocument();
  });

  it('falls back to the file chip when the image cannot be decoded', () => {
    render(
      <AttachmentStrip
        entries={[entry({ key: '1', path: 'broken.png', previewUrl: 'blob:broken' })]}
        onRemove={vi.fn()}
      />,
    );
    fireEvent.error(screen.getByRole('img', { name: 'broken.png' }));
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(screen.getByText('broken.png')).toBeInTheDocument();
    expect(screen.getByText('10 B')).toBeInTheDocument();
  });

  it('names each thumbnail removal button after its file', () => {
    const removed = vi.fn();
    render(
      <AttachmentStrip
        entries={[entry({ key: '1', path: 'shot.png', previewUrl: 'blob:shot' })]}
        onRemove={removed}
      />,
    );
    const button = screen.getByRole('button', { name: 'Remove shot.png' });
    button.focus();
    expect(button).toHaveFocus();
    fireEvent.click(button);
    expect(removed).toHaveBeenCalledExactlyOnceWith(['1']);
  });

  it('shows upload progress over the thumbnail until the file lands', () => {
    const { rerender } = render(
      <AttachmentStrip
        entries={[entry({ key: '1', path: 'shot.png', status: 'uploading', previewUrl: 'blob:s' })]}
        onRemove={vi.fn()}
      />,
    );
    expect(screen.getByText('uploading…')).toBeInTheDocument();
    expect(screen.getByText('uploading…').closest('[aria-hidden="true"]')).toBeNull();
    rerender(
      <AttachmentStrip
        entries={[entry({ key: '1', path: 'shot.png', previewUrl: 'blob:s' })]}
        onRemove={vi.fn()}
      />,
    );
    expect(screen.queryByText('uploading…')).not.toBeInTheDocument();
  });

  it('keeps keyboard focus in the composer after a removal', () => {
    function Composer() {
      const [entries, setEntries] = useState([
        entry({ key: '1', path: 'one.png', previewUrl: 'blob:1' }),
        entry({ key: '2', path: 'notes.md' }),
        entry({ key: '3', path: 'three.png', previewUrl: 'blob:3' }),
      ]);
      return (
        <div>
          <AttachmentStrip
            entries={entries}
            onRemove={(keys) => setEntries((old) => old.filter((row) => !keys.includes(row.key)))}
          />
          <textarea aria-label="Message" />
        </div>
      );
    }
    render(<Composer />);
    const press = (name: string) => {
      const button = screen.getByRole('button', { name });
      button.focus();
      fireEvent.click(button);
    };

    // The item that takes the removed one's place gets focus, else the one before it, else the
    // message box.
    press('Remove one.png');
    expect(screen.getByRole('button', { name: 'Remove three.png' })).toHaveFocus();
    press('Remove notes.md');
    expect(screen.getByRole('button', { name: 'Remove three.png' })).toHaveFocus();
    press('Remove three.png');
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveFocus();
  });

  it('removes every file of a folder when its chip is dismissed', () => {
    const removed = vi.fn();
    render(
      <AttachmentStrip
        entries={[
          entry({ key: '1', path: 'specs/api.md' }),
          entry({ key: '2', path: 'specs/flow.svg' }),
        ]}
        onRemove={removed}
      />,
    );
    screen.getByRole('button', { name: 'Remove specs/' }).click();
    expect(removed).toHaveBeenCalledExactlyOnceWith(['1', '2']);
  });
});

describe('AttachmentStrip when its rows change without a change in count', () => {
  // jsdom lays nothing out: the contents measure as a picture row over a chip row, two chip rows
  // while one still says it is uploading, or one chip row.
  const PICTURES_AND_CHIPS = 175;
  const TWO_CHIP_ROWS = 73;
  const CHIP_ROW = 39;
  const UPLOADING = 'uploading…';
  const offsetHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetHeight')!;
  let motions: string[][] = [];
  let reads: string[] = [];

  beforeEach(() => {
    motions = [];
    reads = [];
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => ({ matches: false }) as MediaQueryList),
    );
    const contentHeight = (content: Element | null) => {
      if (content?.querySelector('img')) return PICTURES_AND_CHIPS;
      return content?.textContent?.includes(UPLOADING) ? TWO_CHIP_ROWS : CHIP_ROW;
    };
    Object.defineProperty(HTMLElement.prototype, 'offsetHeight', {
      configurable: true,
      get(this: HTMLElement) {
        const frame = this.parentElement;
        if (!frame?.hasAttribute('data-attachment-strip')) return 0;
        reads.push(frame.style.height);
        return contentHeight(this);
      },
    });
    Object.defineProperty(HTMLElement.prototype, 'getBoundingClientRect', {
      configurable: true,
      value(this: HTMLElement) {
        let height = 0;
        if (this.hasAttribute('data-attachment-strip')) {
          height = this.style.height
            ? Number.parseFloat(this.style.height)
            : contentHeight(this.firstElementChild);
        }
        return { height, width: 0, top: 0, left: 0, right: 0, bottom: height, x: 0, y: 0 };
      },
    });
    Object.defineProperty(HTMLDivElement.prototype, 'animate', {
      configurable: true,
      value(keyframes: Keyframe[]) {
        motions.push(keyframes.map((keyframe) => String(keyframe.height)));
        return { cancel() {}, onfinish: null };
      },
    });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    Object.defineProperty(HTMLElement.prototype, 'offsetHeight', offsetHeight);
    delete (HTMLElement.prototype as unknown as { getBoundingClientRect?: unknown })
      .getBoundingClientRect;
    delete (HTMLDivElement.prototype as unknown as { animate?: unknown }).animate;
  });

  it('eases down to the chip in the same commit that draws it', () => {
    render(
      <AttachmentStrip
        entries={[
          entry({ key: '1', path: 'shot.png', previewUrl: 'blob:shot' }),
          entry({ key: '2', path: 'notes.md' }),
        ]}
        onRemove={vi.fn()}
      />,
    );
    expect(motions).toEqual([]);
    reads = [];

    fireEvent.error(screen.getByRole('img', { name: 'shot.png' }));
    // Held at the picture row's height while the chips are measured.
    expect(reads).toEqual([`${PICTURES_AND_CHIPS}px`]);
    expect(motions).toEqual([[`${PICTURES_AND_CHIPS}px`, `${CHIP_ROW}px`]]);
  });

  it('eases down to the reason in the same commit when a picture upload is refused', () => {
    const shot = entry({
      key: '1',
      path: 'shot.png',
      previewUrl: 'blob:shot',
      status: 'uploading',
    });
    const notes = entry({ key: '2', path: 'notes.md' });
    const { rerender } = render(<AttachmentStrip entries={[shot, notes]} onRemove={vi.fn()} />);
    reads = [];

    const refused = { ...shot, previewUrl: undefined, status: 'rejected' as const, error: 'nope' };
    rerender(<AttachmentStrip entries={[refused, notes]} onRemove={vi.fn()} />);
    expect(screen.getByText('nope')).toBeInTheDocument();
    expect(reads).toEqual([`${PICTURES_AND_CHIPS}px`]);
    expect(motions).toEqual([[`${PICTURES_AND_CHIPS}px`, `${CHIP_ROW}px`]]);
  });

  it('eases down in the same commit when the last upload lands and the chips unwrap', () => {
    const chips = [1, 2, 3].map((n) =>
      entry({ key: String(n), path: `build-output-000${n}.log`, status: 'uploading' }),
    );
    const landed = (count: number) =>
      chips.map((chip, index) => (index < count ? { ...chip, status: 'ready' as const } : chip));
    const { rerender } = render(<AttachmentStrip entries={chips} onRemove={vi.fn()} />);
    expect(screen.getAllByText(UPLOADING)).toHaveLength(3);
    expect(motions).toEqual([]);

    // Two land and the chips still wrap: nothing moves, and nothing is held.
    rerender(<AttachmentStrip entries={landed(2)} onRemove={vi.fn()} />);
    expect(motions).toEqual([]);
    expect(document.querySelector<HTMLElement>('[data-attachment-strip]')!.style.height).toBe('');

    reads = [];
    rerender(<AttachmentStrip entries={landed(3)} onRemove={vi.fn()} />);
    expect(reads).toEqual([`${TWO_CHIP_ROWS}px`]);
    expect(motions).toEqual([[`${TWO_CHIP_ROWS}px`, `${CHIP_ROW}px`]]);
  });
});
