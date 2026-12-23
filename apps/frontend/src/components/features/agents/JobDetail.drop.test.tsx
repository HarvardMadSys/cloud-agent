// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { uploadAttachment } from '@/lib/api/attachments';
import { JobDetail } from './JobDetail';

answerQueue('ajob_drop', 'running');

const RUNNING = displayJob({
  id: 'ajob_drop',
  title: 'Write the schema notes',
  prompt: 'Write the schema notes',
  state: 'running',
});

function droppedFile(fullPath: string) {
  const name = fullPath.split('/').pop()!;
  return {
    isFile: true,
    isDirectory: false,
    fullPath,
    file: (ok: (file: File) => void) => ok(new File(['data'], name)),
    createReader: () => ({ readEntries: (ok: (entries: never[]) => void) => ok([]) }),
  };
}

/** A folder the browser cannot list, such as one the reader has no access to. */
function unreadableFolder(fullPath: string) {
  return {
    ...droppedFile(fullPath),
    isFile: false,
    isDirectory: true,
    createReader: () => ({
      readEntries: (_ok: unknown, fail: (error: unknown) => void) => fail(new Error('denied')),
    }),
  };
}

async function drop(...entries: unknown[]) {
  const box = screen.getByLabelText('Add a follow-up');
  await act(async () => {
    fireEvent.drop(box.closest('form')!, {
      dataTransfer: {
        types: ['Files'],
        items: entries.map((entry) => ({ kind: 'file', webkitGetAsEntry: () => entry })),
        files: [],
      },
    });
  });
}

beforeEach(() => {
  vi.mocked(uploadAttachment).mockImplementation(async () => ({ id: 12 }));
});

afterEach(() => {
  cleanup();
  vi.mocked(uploadAttachment).mockReset();
  localStorage.clear();
});

describe('a drop onto the follow-up box', () => {
  it('attaches what it can read and says how many items it left out, and why', async () => {
    render(<JobDetail job={RUNNING} />);
    await drop(droppedFile('/notes.md'), unreadableFolder('/private'));

    expect(
      await screen.findByText('1 dropped item was not attached: it could not be read.'),
    ).toHaveAttribute('role', 'alert');
    await waitFor(() => expect(uploadAttachment).toHaveBeenCalledTimes(1));
    expect(vi.mocked(uploadAttachment).mock.calls[0]![1]).toBe('notes.md');
  });

  it('keeps Send off until every drop has been read', async () => {
    render(<JobDetail job={RUNNING} />);
    fireEvent.change(screen.getByLabelText('Add a follow-up'), { target: { value: 'Read these' } });
    const send = screen.getByRole('button', { name: 'Queue' });
    expect(send).toBeEnabled();

    let finish = () => {};
    const slow = {
      ...droppedFile('/slow.md'),
      file: (ok: (file: File) => void) => {
        finish = () => ok(new File(['data'], 'slow.md'));
      },
    };
    await drop(slow);
    await drop(droppedFile('/quick.md'));
    await waitFor(() => expect(uploadAttachment).toHaveBeenCalledTimes(1));
    await act(async () => {});
    expect(send).toBeDisabled();

    await act(async () => finish());
    await waitFor(() => expect(uploadAttachment).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(send).toBeEnabled());
  });

  it('leaves a drop of text to the message box', () => {
    render(<JobDetail job={RUNNING} />);
    const box = screen.getByLabelText('Add a follow-up');
    const dataTransfer = { types: ['text/plain'], items: [], files: [] };
    expect(fireEvent.dragOver(box, { dataTransfer })).toBe(true);
    expect(fireEvent.drop(box, { dataTransfer })).toBe(true);
  });

  it('says nothing when it attaches everything it was given', async () => {
    render(<JobDetail job={RUNNING} />);
    await drop(droppedFile('/notes.md'));

    await waitFor(() => expect(uploadAttachment).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(/not attached/)).not.toBeInTheDocument();
  });
});
