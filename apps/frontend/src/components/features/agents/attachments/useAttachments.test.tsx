// @vitest-environment jsdom
import { StrictMode, type ClipboardEvent, type ReactNode } from 'react';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { deleteAttachment, uploadAttachment, type AttachmentApi } from '@/lib/api/attachments';
import { agentConfig } from '@/test/connectionConfig';
import type { Translator } from '@/lib/i18n/translate';
import { useAttachments } from './useAttachments';

vi.mock('@/lib/api/attachments', () => ({
  uploadAttachment: vi.fn(),
  deleteAttachment: vi.fn(),
}));

const t: Translator = (key) => key;
const limits = { ...agentConfig().attachment_limits, max_files: 1 };
const wrapper = ({ children }: { children: ReactNode }) => <StrictMode>{children}</StrictMode>;

function deferredUpload() {
  let resolve!: (saved: AttachmentApi) => void;
  let reject!: (cause: Error) => void;
  const promise = new Promise<AttachmentApi>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

function file(name: string, size = 4) {
  return new File(['x'.repeat(size)], name);
}

function image(name = 'image.png') {
  return new File(['pixels'], name, { type: 'image/png' });
}

function saved(id: number): AttachmentApi {
  return { id };
}

function held({ entries }: ReturnType<typeof useAttachments>) {
  const live = entries.filter((entry) => entry.status !== 'rejected');
  return { count: live.length, bytes: live.reduce((sum, entry) => sum + entry.size, 0) };
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(deleteAttachment).mockResolvedValue(undefined);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('useAttachments reservation ownership', () => {
  it.each(['remove', 'reset'] as const)(
    'keeps file and byte limits after %s and a late rejected upload',
    async (discard) => {
      for (const bounds of [
        { ...limits, max_total_bytes: 100 },
        { ...limits, max_files: 10, max_total_bytes: 4 },
      ]) {
        const removed = deferredUpload();
        const current = deferredUpload();
        vi.mocked(uploadAttachment)
          .mockReset()
          .mockReturnValueOnce(removed.promise)
          .mockReturnValueOnce(current.promise);
        const { result, unmount } = renderHook(() => useAttachments(t, bounds), { wrapper });

        act(() => result.current.add([file('removed.txt')]));
        act(() => {
          if (discard === 'remove') result.current.remove([result.current.entries[0]!.key]);
          else result.current.reset();
          result.current.add([file('current.txt')]);
        });
        await act(async () => removed.reject(new Error('late failure')));
        act(() => result.current.add([file('over-limit.txt')]));

        expect(uploadAttachment).toHaveBeenCalledTimes(2);
        expect(result.current.entries).toMatchObject([
          { path: 'current.txt', status: 'uploading' },
          {
            path: 'over-limit.txt',
            status: 'rejected',
            error: bounds.max_files === 1 ? 'attach.errorTooMany' : 'attach.errorTotalTooLarge',
          },
        ]);
        expect(held(result.current)).toEqual({ count: 1, bytes: 4 });
        await act(async () => current.resolve(saved(2)));
        expect(result.current.ids).toEqual([2]);
        unmount();
      }
    },
  );

  it.each(['remove', 'reset'] as const)(
    'deletes a late successful upload after %s without reviving its entry',
    async (discard) => {
      const removed = deferredUpload();
      const current = deferredUpload();
      vi.mocked(uploadAttachment)
        .mockReturnValueOnce(removed.promise)
        .mockReturnValueOnce(current.promise);
      vi.mocked(deleteAttachment).mockRejectedValueOnce(new Error('cleanup unavailable'));
      const { result } = renderHook(() => useAttachments(t, limits), { wrapper });

      act(() => result.current.add([file('removed.txt')]));
      act(() => {
        if (discard === 'remove') result.current.remove([result.current.entries[0]!.key]);
        else result.current.reset();
        result.current.add([file('current.txt')]);
      });
      await act(async () => removed.resolve(saved(1)));
      await act(async () => current.resolve(saved(2)));

      expect(deleteAttachment).toHaveBeenCalledExactlyOnceWith(1);
      expect(result.current.entries).toMatchObject([
        { path: 'current.txt', status: 'ready', id: 2 },
      ]);
      expect(result.current.ids).toEqual([2]);
      expect(held(result.current)).toEqual({ count: 1, bytes: 4 });
      expect(result.current.uploading).toBe(false);
      act(() => result.current.add([file('over-limit.txt')]));
      expect(uploadAttachment).toHaveBeenCalledTimes(2);
    },
  );

  it('says an empty file is empty without sending it or spending a slot', async () => {
    const upload = deferredUpload();
    vi.mocked(uploadAttachment).mockReturnValueOnce(upload.promise);
    const { result } = renderHook(() => useAttachments(t, limits), { wrapper });

    const empty = new File([], '__init__.py');
    act(() => result.current.add([empty, file('main.py')]));

    expect(uploadAttachment).toHaveBeenCalledExactlyOnceWith(
      expect.any(File),
      'main.py',
      expect.any(Function),
    );
    expect(result.current.entries).toMatchObject([
      { path: '__init__.py', status: 'rejected', error: 'attach.errorEmpty' },
      { path: 'main.py', status: 'uploading' },
    ]);
    // max_files is 1 here: the empty file left the one slot to main.py.
    expect(held(result.current).count).toBe(1);
    await act(async () => upload.resolve(saved(3)));
    expect(result.current.ids).toEqual([3]);
  });

  it('no longer wants a file that was removed, or whose composer has gone', () => {
    vi.mocked(uploadAttachment).mockReturnValue(deferredUpload().promise);
    const { result, unmount } = renderHook(() => useAttachments(t, { ...limits, max_files: 10 }), {
      wrapper,
    });
    act(() => result.current.add([file('a.txt'), file('b.txt')]));
    const wanted = vi.mocked(uploadAttachment).mock.calls.map((call) => call[2]);
    expect(wanted.map((still) => still())).toEqual([true, true]);
    act(() => result.current.remove([result.current.entries[0]!.key]));
    expect(wanted.map((still) => still())).toEqual([false, true]);
    unmount();
    expect(wanted.map((still) => still())).toEqual([false, false]);
  });

  it('refuses a second file at a path until the first is gone', async () => {
    vi.mocked(uploadAttachment).mockResolvedValueOnce(saved(1)).mockResolvedValueOnce(saved(2));
    const { result } = renderHook(() => useAttachments(t, { ...limits, max_files: 10 }), {
      wrapper,
    });

    await act(async () => result.current.add([file('report.csv'), file('report.csv')]));
    expect(uploadAttachment).toHaveBeenCalledOnce();
    expect(result.current.entries).toMatchObject([
      { path: 'report.csv', status: 'ready' },
      { path: 'report.csv', status: 'rejected', error: 'attach.errorDuplicate' },
    ]);

    act(() => result.current.remove(result.current.entries.map(({ key }) => key)));
    await act(async () => result.current.add([file('report.csv')]));
    expect(result.current.ids).toEqual([2]);
  });

  it('asks for a shorter name without sending a file the sandbox cannot write', () => {
    const { result } = renderHook(() => useAttachments(t, limits), { wrapper });

    const path = `${'文'.repeat(100)}.pdf`;
    act(() => result.current.add([file(path)]));

    expect(uploadAttachment).not.toHaveBeenCalled();
    expect(result.current.entries).toMatchObject([
      { path, status: 'rejected', error: 'attach.errorNameTooLong' },
    ]);
    expect(held(result.current).count).toBe(0);
  });

  it('preserves a visible failure and admits a retry with the released slot', async () => {
    const first = deferredUpload();
    const retry = deferredUpload();
    vi.mocked(uploadAttachment)
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(retry.promise);
    const { result } = renderHook(() => useAttachments(t, limits), { wrapper });

    act(() => result.current.add([file('first.txt'), file('too-many.txt')]));
    expect(uploadAttachment).toHaveBeenCalledTimes(1);
    await act(async () => first.reject(new Error('server refused upload')));
    expect(result.current.entries[0]).toMatchObject({
      path: 'first.txt',
      status: 'rejected',
      error: 'server refused upload',
    });
    expect(held(result.current)).toEqual({ count: 0, bytes: 0 });
    expect(result.current.uploading).toBe(false);

    act(() => {
      result.current.remove([result.current.entries[0]!.key]);
      result.current.add([file('retry.txt'), file('still-too-many.txt')]);
    });
    expect(uploadAttachment).toHaveBeenCalledTimes(2);
    expect(result.current.entries.at(-1)).toMatchObject({
      path: 'still-too-many.txt',
      status: 'rejected',
      error: 'attach.errorTooMany',
    });
    await act(async () => retry.resolve(saved(7)));
    expect(result.current.ids).toEqual([7]);
  });

  it('removes a ready upload once in StrictMode and preserves admission limits', async () => {
    vi.mocked(uploadAttachment).mockResolvedValueOnce(saved(1)).mockResolvedValueOnce(saved(2));
    const { result } = renderHook(() => useAttachments(t, limits), { wrapper });

    await act(async () => result.current.add([file('first.txt')]));
    const key = result.current.entries[0]!.key;
    act(() => result.current.remove([key]));
    await act(async () => {
      result.current.remove([key]);
      result.current.add([file('second.txt'), file('too-many.txt')]);
    });

    expect(deleteAttachment).toHaveBeenCalledExactlyOnceWith(1);
    expect(uploadAttachment).toHaveBeenCalledTimes(2);
    expect(result.current.ids).toEqual([2]);
    expect(held(result.current).count).toBe(1);
    expect(result.current.entries.at(-1)).toMatchObject({ status: 'rejected' });
  });

  it('keeps already ready uploads when resetting after submission', async () => {
    vi.mocked(uploadAttachment).mockResolvedValueOnce(saved(1));
    const { result } = renderHook(() => useAttachments(t, limits), { wrapper });

    await act(async () => result.current.add([file('claimed.txt')]));
    act(() => result.current.reset());

    expect(deleteAttachment).not.toHaveBeenCalled();
    expect(result.current.entries).toEqual([]);
    expect(held(result.current)).toEqual({ count: 0, bytes: 0 });
  });
});

describe('uploads a composer leaves behind', () => {
  it('deletes ready and late uploads that were never sent', async () => {
    const late = deferredUpload();
    vi.mocked(uploadAttachment).mockResolvedValueOnce(saved(1)).mockReturnValueOnce(late.promise);
    const bounds = { ...limits, max_files: 10 };
    const { result, unmount } = renderHook(() => useAttachments(t, bounds), { wrapper });
    await act(async () => result.current.add([file('ready.txt')]));
    act(() => result.current.add([file('late.txt')]));

    unmount();
    await act(async () => late.resolve(saved(2)));

    expect(
      vi
        .mocked(deleteAttachment)
        .mock.calls.map(([id]) => id)
        .sort(),
    ).toEqual([1, 2]);
  });

  it.each(['read', 'refused'] as const)(
    'uploads nothing, and says nothing, when a drop is %s after it has gone',
    async (outcome) => {
      const notify = vi.fn();
      vi.mocked(uploadAttachment).mockResolvedValue(saved(1));
      const bounds = { ...limits, max_files: 10 };
      const { result, unmount } = renderHook(() => useAttachments(t, bounds), { wrapper });
      const drop = () => {
        let settle = () => {};
        const entry = {
          isFile: true,
          isDirectory: false,
          fullPath: '/notes.md',
          file: (ok: (found: File) => void, fail: (cause: Error) => void) => {
            settle = () => (outcome === 'read' ? ok(file('notes.md')) : fail(new Error('moved')));
          },
        };
        const transfer = {
          items: [{ kind: 'file', webkitGetAsEntry: () => entry }],
          files: [],
        } as unknown as DataTransfer;
        const read = result.current.addDropped(transfer, notify);
        return async () => {
          settle();
          await read;
        };
      };
      // StrictMode has run the effects twice, and the composer is still here.
      let finish!: () => Promise<void>;
      act(() => (finish = drop()));
      await act(async () => finish());
      expect(uploadAttachment).toHaveBeenCalledTimes(outcome === 'read' ? 1 : 0);
      expect(notify).toHaveBeenCalledTimes(outcome === 'read' ? 0 : 1);

      act(() => result.current.reset());
      act(() => (finish = drop()));
      unmount();
      await act(async () => finish());
      expect(uploadAttachment).toHaveBeenCalledTimes(outcome === 'read' ? 1 : 0);
      expect(notify).toHaveBeenCalledTimes(outcome === 'read' ? 0 : 1);
    },
  );

  it.each([true, false])(
    'waits for a submission in flight, and keeps what it delivered (accepted: %s)',
    async (accepted) => {
      vi.mocked(uploadAttachment).mockResolvedValueOnce(saved(1));
      const { result, unmount } = renderHook(() => useAttachments(t, limits), { wrapper });
      await act(async () => result.current.add([file('sent.txt')]));
      let answer!: { resolve: () => void; reject: (cause: Error) => void };
      const submission = new Promise<void>((resolve, reject) => (answer = { resolve, reject }));
      const sent = result.current.whileSending(submission).catch(() => {});

      unmount();
      await act(async () => Promise.resolve());
      expect(deleteAttachment).not.toHaveBeenCalled();
      await act(async () => {
        if (accepted) answer.resolve();
        else answer.reject(new Error('refused'));
        await sent;
      });

      if (accepted) expect(deleteAttachment).not.toHaveBeenCalled();
      else expect(deleteAttachment).toHaveBeenCalledExactlyOnceWith(1);
    },
  );

  it.each([
    ['a closed page', false, false, true],
    ['a page kept for Back', true, false, false],
    ['a page closed mid-submission', false, true, false],
  ] as const)('on %s', async (_name, persisted, submitting, deletes) => {
    vi.mocked(uploadAttachment).mockResolvedValueOnce(saved(1));
    const { result } = renderHook(() => useAttachments(t, limits), { wrapper });
    await act(async () => result.current.add([file('draft.txt')]));
    if (submitting) void result.current.whileSending(new Promise(() => {}));

    const event = new Event('pagehide') as PageTransitionEvent;
    Object.defineProperty(event, 'persisted', { value: persisted });
    window.dispatchEvent(event);

    if (deletes) expect(deleteAttachment).toHaveBeenCalledExactlyOnceWith(1, { keepalive: true });
    else expect(deleteAttachment).not.toHaveBeenCalled();
  });

  it('gives a pasted image a local preview it revokes when the file is discarded', async () => {
    let made = 0;
    const created = vi.fn<(blob: Blob) => string>(() => `blob:${(made += 1)}`);
    const revoked = vi.fn();
    vi.stubGlobal('URL', { createObjectURL: created, revokeObjectURL: revoked });
    vi.mocked(uploadAttachment).mockResolvedValueOnce(saved(1));
    const { result } = renderHook(() => useAttachments(t, limits), { wrapper });

    await act(async () => result.current.add([image()]));

    expect(created).toHaveBeenCalledOnce();
    expect(result.current.entries[0]!.previewUrl).toBe('blob:1');
    expect(result.current.ids).toEqual([1]);

    act(() => result.current.remove([result.current.entries[0]!.key]));
    expect(revoked).toHaveBeenCalledExactlyOnceWith('blob:1');
  });

  it('leaves copied spreadsheet cells to the box, though a picture of them comes along', () => {
    const { result } = renderHook(() => useAttachments(t, limits), { wrapper });
    const preventDefault = vi.fn();
    const clipboardData = { files: [image()], getData: () => 'Region\tSales' };

    act(() =>
      result.current.onPaste({
        clipboardData,
        preventDefault,
      } as unknown as ClipboardEvent<HTMLTextAreaElement>),
    );

    expect(preventDefault).not.toHaveBeenCalled();
    expect(result.current.entries).toEqual([]);
    expect(uploadAttachment).not.toHaveBeenCalled();
  });

  it('revokes every live preview on reset, and leaves plain files without one', async () => {
    let made = 0;
    const created = vi.fn<(blob: Blob) => string>(() => `blob:${(made += 1)}`);
    const revoked = vi.fn();
    vi.stubGlobal('URL', { createObjectURL: created, revokeObjectURL: revoked });
    vi.mocked(uploadAttachment).mockResolvedValue(saved(1));
    const bounds = { ...limits, max_files: 10 };
    const { result } = renderHook(() => useAttachments(t, bounds), { wrapper });

    await act(async () => result.current.add([image(), file('notes.txt')]));

    expect(created).toHaveBeenCalledOnce();
    expect(result.current.entries.map((row) => row.previewUrl)).toEqual(['blob:1', undefined]);

    act(() => result.current.reset());
    expect(revoked).toHaveBeenCalledExactlyOnceWith('blob:1');
  });

  it('revokes a preview when the server refuses the upload, and on unmount', async () => {
    let made = 0;
    const created = vi.fn<(blob: Blob) => string>(() => `blob:${(made += 1)}`);
    const revoked = vi.fn();
    vi.stubGlobal('URL', { createObjectURL: created, revokeObjectURL: revoked });
    const refused = deferredUpload();
    vi.mocked(uploadAttachment)
      .mockReturnValueOnce(refused.promise)
      .mockResolvedValueOnce(saved(2));
    const { result, unmount } = renderHook(() => useAttachments(t, { ...limits, max_files: 5 }), {
      wrapper,
    });

    await act(async () => result.current.add([image('a.png'), image('b.png')]));
    await act(async () => refused.reject(new Error('quota exceeded')));

    expect(result.current.entries).toMatchObject([
      { path: 'a.png', status: 'rejected', error: 'quota exceeded', previewUrl: undefined },
      { path: 'b.png', status: 'ready', previewUrl: 'blob:2' },
    ]);
    expect(revoked).toHaveBeenCalledExactlyOnceWith('blob:1');

    unmount();
    expect(revoked).toHaveBeenCalledTimes(2);
    expect(revoked).toHaveBeenLastCalledWith('blob:2');
  });

  it('makes no preview for an image that was rejected', () => {
    const created = vi.fn<(blob: Blob) => string>(() => 'blob:rejected');
    const revoked = vi.fn();
    vi.stubGlobal('URL', { createObjectURL: created, revokeObjectURL: revoked });
    const { result } = renderHook(() => useAttachments(t, { ...limits, max_files: 0 }), {
      wrapper,
    });

    act(() => result.current.add([image()]));

    expect(result.current.entries).toMatchObject([
      { path: 'image.png', status: 'rejected', error: 'attach.errorTooMany' },
    ]);
    expect(result.current.entries[0]!.previewUrl).toBeUndefined();
    expect(created).not.toHaveBeenCalled();
    expect(revoked).not.toHaveBeenCalled();
  });

  it('makes no preview for an image inside a picked folder, which shows as the folder', async () => {
    const created = vi.fn<(blob: Blob) => string>(() => 'blob:folder');
    vi.stubGlobal('URL', { createObjectURL: created, revokeObjectURL: vi.fn() });
    vi.mocked(uploadAttachment).mockResolvedValue(saved(1));
    const nested = image('a.png');
    Object.defineProperty(nested, 'webkitRelativePath', { value: 'shots/a.png' });
    const { result } = renderHook(() => useAttachments(t, limits), { wrapper });

    await act(async () => result.current.add([nested]));

    expect(result.current.entries).toMatchObject([{ path: 'shots/a.png', status: 'ready' }]);
    expect(result.current.entries[0]!.previewUrl).toBeUndefined();
    expect(created).not.toHaveBeenCalled();
  });

  it('falls back to a chip when the browser cannot make object URLs', async () => {
    vi.stubGlobal('URL', {});
    vi.mocked(uploadAttachment).mockResolvedValueOnce(saved(1));
    const { result } = renderHook(() => useAttachments(t, limits), { wrapper });

    await act(async () => result.current.add([image()]));

    expect(result.current.entries[0]!.previewUrl).toBeUndefined();
    expect(result.current.ids).toEqual([1]);
  });
});
