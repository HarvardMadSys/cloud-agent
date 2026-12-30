// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import {
  anchor,
  copied,
  next,
  openPage,
  page,
  pasteImage,
  props,
  ready,
  send,
  userId,
} from '@/test/sideChatPage';
import { agentConfig, offering, waitingBody } from '@/test/connectionConfig';
import {
  act,
  cleanup,
  createEvent,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  cancelAgentJob,
  forkAgentJob,
  getAgentJob,
  getAgentJobThread,
  type AgentJobApi,
} from '@/lib/api/agents';
import { getThreadQueue, submitThreadMessage } from '@/lib/api/pendingMessages';
import { resetAgentPush, setAgentPushLive } from '../agentPush';
import { SideChat } from './SideChat';
import { loadPopupParts } from '@/test/popupParts';
import { deleteAttachment, uploadAttachment, type AttachmentApi } from '@/lib/api/attachments';
import { APIError } from '@/lib/utils/errors';

const toast = vi.hoisted(() => Object.assign(vi.fn(), { success: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: toast }));

/** What it says of a message sent before the side chat was ready. */
const HELD = 'Your message sends once the side chat is ready.';

beforeAll(loadPopupParts);
beforeEach(openPage);
afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.restoreAllMocks();
});

describe('sending in a side chat', () => {
  it('waits for a pasted image upload before sending its attachment ID and clears it after success', async () => {
    let resolveUpload!: (attachment: AttachmentApi) => void;
    vi.mocked(uploadAttachment).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveUpload = resolve;
      }),
    );
    render(<SideChat {...props()} />);
    await ready();
    const paste = pasteImage();
    expect(paste.defaultPrevented).toBe(true);
    expect(uploadAttachment).toHaveBeenCalledTimes(1);
    const [file, path] = vi.mocked(uploadAttachment).mock.calls[0]!;
    expect(file.name).toMatch(/^pasted-image-.+\.png$/);
    expect(path).toBe(file.name);
    expect(screen.getByRole('img', { name: file.name })).toBeVisible();
    expect(screen.getByText('uploading…')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Send side chat message' })).toBeDisabled();
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message side chat' }), {
      key: 'Enter',
    });
    expect(submitThreadMessage).not.toHaveBeenCalled();
    await act(async () => {
      resolveUpload({ id: 42 });
    });
    expect(screen.getByRole('button', { name: 'Send side chat message' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledExactlyOnceWith(
        'side',
        waitingBody('Why keep the files?', { model: 'model-a', attachment_ids: [42] }),
      ),
    );
    await waitFor(() =>
      expect(screen.queryByRole('img', { name: file.name })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole('textbox', { name: 'Message side chat' })).toHaveValue('');
  });

  it('attaches dropped files, and holds Send until they are read and uploaded', async () => {
    render(<SideChat {...props()} />);
    await ready();
    const file = vi.fn<(ok: (file: File) => void) => void>();
    const entry = { isFile: true, isDirectory: false, fullPath: '/notes.md', file };
    const items = [{ kind: 'file', webkitGetAsEntry: () => entry }];
    await act(async () => {
      fireEvent.drop(screen.getByRole('textbox', { name: 'Message side chat' }), {
        dataTransfer: { types: ['Files'], items, files: [] },
      });
    });
    const sendButton = screen.getByRole('button', { name: 'Send side chat message' });
    expect(sendButton).toBeDisabled();
    await act(async () => file.mock.calls[0]![0](new File(['data'], 'notes.md')));
    await waitFor(() => expect(sendButton).toBeEnabled());
    fireEvent.click(sendButton);
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledExactlyOnceWith(
        'side',
        waitingBody('Why keep the files?', { model: 'model-a', attachment_ids: [42] }),
      ),
    );
  });

  it('keeps a pasted image and draft when sending fails so the same attachment can be retried', async () => {
    vi.mocked(submitThreadMessage).mockRejectedValueOnce(new Error('Try sending again'));
    render(<SideChat {...props()} />);
    await ready();
    pasteImage();
    const [file] = vi.mocked(uploadAttachment).mock.calls[0]!;
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Send side chat message' })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Try sending again');
    expect(screen.getByRole('textbox', { name: 'Message side chat' })).toHaveValue(
      'Why keep the files?',
    );
    expect(screen.getByRole('img', { name: file.name })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(2));
    expect(submitThreadMessage).toHaveBeenLastCalledWith(
      'side',
      waitingBody('Why keep the files?', { model: 'model-a', attachment_ids: [42] }),
    );
    expect(uploadAttachment).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(screen.queryByRole('img', { name: file.name })).not.toBeInTheDocument(),
    );
  });

  it('removes a pasted image before sending and preserves ordinary text paste', async () => {
    render(<SideChat {...props()} />);
    await ready();
    const textPaste = createEvent.paste(
      screen.getByRole('textbox', { name: 'Message side chat' }),
      {
        clipboardData: {
          items: [{ kind: 'string', type: 'text/plain', getAsFile: () => null }],
          files: [],
        },
      },
    );
    fireEvent(screen.getByRole('textbox', { name: 'Message side chat' }), textPaste);
    expect(textPaste.defaultPrevented).toBe(false);
    expect(uploadAttachment).not.toHaveBeenCalled();
    pasteImage();
    const [file] = vi.mocked(uploadAttachment).mock.calls[0]!;
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Send side chat message' })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole('button', { name: `Remove ${file.name}` }));
    await waitFor(() => expect(deleteAttachment).toHaveBeenCalledExactlyOnceWith(42));
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledExactlyOnceWith(
        'side',
        waitingBody('Why keep the files?', { model: 'model-a' }),
      ),
    );
  });

  it('clears staged images together with side chat drafts', async () => {
    render(<SideChat {...props()} />);
    await ready();
    pasteImage();
    const [file] = vi.mocked(uploadAttachment).mock.calls[0]!;
    expect(screen.getByRole('img', { name: file.name })).toBeVisible();
    act(() => {
      window.dispatchEvent(new CustomEvent('agents:side-chat-drafts-cleared', { detail: userId }));
    });
    expect(screen.getByRole('textbox', { name: 'Message side chat' })).toHaveValue('');
    expect(screen.queryByRole('img', { name: file.name })).not.toBeInTheDocument();
  });

  it('does not stage another image while the message is being submitted', async () => {
    let releaseSubmission!: () => void;
    const submit = vi.mocked(submitThreadMessage).getMockImplementation()!;
    vi.mocked(submitThreadMessage).mockImplementationOnce(async (...args) => {
      await new Promise<void>((resolve) => {
        releaseSubmission = resolve;
      });
      return submit(...args);
    });
    render(<SideChat {...props()} />);
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    const paste = pasteImage();
    expect(paste.defaultPrevented).toBe(false);
    expect(uploadAttachment).not.toHaveBeenCalled();
    await act(async () => releaseSubmission());
    await screen.findByRole('button', { name: 'Stop side chat' });
  });

  it('keeps what was typed while a message was being sent', async () => {
    let releaseSubmission!: () => void;
    const submit = vi.mocked(submitThreadMessage).getMockImplementation()!;
    vi.mocked(submitThreadMessage).mockImplementationOnce(async (...args) => {
      await new Promise<void>((resolve) => {
        releaseSubmission = resolve;
      });
      return submit(...args);
    });
    render(<SideChat {...props()} />);
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() => expect(releaseSubmission).toBeDefined());
    fireEvent.change(screen.getByRole('textbox', { name: 'Message side chat' }), {
      target: { value: 'And what about the logs?' },
    });
    await act(async () => releaseSubmission());
    await screen.findByRole('button', { name: 'Stop side chat' });
    expect(submitThreadMessage).toHaveBeenCalledExactlyOnceWith(
      'side',
      waitingBody('Why keep the files?', { model: 'model-a' }),
    );
    expect(screen.getByRole('textbox', { name: 'Message side chat' })).toHaveValue(
      'And what about the logs?',
    );
  });

  it('moves the focus from Send to the box while the message is on its way', async () => {
    vi.mocked(submitThreadMessage).mockReturnValueOnce(new Promise(() => {}));
    render(<SideChat {...props()} />);
    await ready();
    const sendButton = screen.getByRole('button', { name: 'Send side chat message' });
    sendButton.focus();
    fireEvent.click(sendButton);
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledOnce());
    expect(screen.getByRole('textbox', { name: 'Message side chat' })).toHaveFocus();
  });

  it('is empty on return when the reader left before the answer, and sends nothing twice', async () => {
    let answered!: () => void;
    const submit = vi.mocked(submitThreadMessage).getMockImplementation()!;
    vi.mocked(submitThreadMessage).mockImplementationOnce(async (...args) => {
      await new Promise<void>((resolve) => (answered = resolve));
      return submit(...args);
    });
    const view = render(<SideChat {...props()} />);
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() => expect(answered).toBeDefined());
    view.unmount();
    await act(async () => answered());

    render(<SideChat {...props()} />);
    await screen.findByRole('button', { name: 'Stop side chat' });
    expect(screen.getByRole('textbox')).toHaveValue('');
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
    expect(submitThreadMessage).toHaveBeenCalledOnce();
  });

  it.each([
    ['as it was left', 'Why keep the files?', ''],
    ['with the draft changed since', 'And the logs?', 'And the logs?'],
  ])('shows a message that arrives after a return, %s', async (_how, text, left) => {
    let answered!: () => void;
    const submit = vi.mocked(submitThreadMessage).getMockImplementation()!;
    vi.mocked(submitThreadMessage).mockImplementationOnce(async (...args) => {
      await new Promise<void>((resolve) => (answered = resolve));
      return submit(...args);
    });
    const view = render(<SideChat {...props()} />);
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() => expect(answered).toBeDefined());
    view.unmount();

    render(<SideChat {...props()} />);
    const send = screen.getByRole('button', { name: 'Send side chat message' });
    await waitFor(() => expect(send).toBeEnabled());
    fireEvent.change(screen.getByRole('textbox'), { target: { value: text } });
    await act(async () => answered());
    expect(await screen.findByRole('button', { name: 'Stop side chat' })).toBeVisible();
    expect(screen.getByRole('textbox')).toHaveValue(left);
  });

  it('shows where a message waits that arrives after a return, if a turn still runs', async () => {
    // The clock would read the queue every few seconds without it.
    setAgentPushLive(true);
    let answered!: () => void;
    const submit = vi.mocked(submitThreadMessage).getMockImplementation()!;
    vi.mocked(submitThreadMessage).mockImplementationOnce(async (...args) => {
      await new Promise<void>((resolve) => (answered = resolve));
      return submit(...args);
    });
    page.jobs = [copied, next];
    const view = render(<SideChat {...props()} />);
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() => expect(answered).toBeDefined());
    view.unmount();

    render(<SideChat {...props()} />);
    await screen.findByRole('button', { name: 'Stop side chat' });
    expect(screen.queryByRole('region', { name: 'Queued messages' })).not.toBeInTheDocument();
    await act(async () => answered());
    const queued = await screen.findByRole('region', { name: 'Queued messages' });
    expect(within(queued).getByText('Why keep the files?')).toBeInTheDocument();
    expect(screen.getByRole('textbox')).toHaveValue('');
  });

  it('keeps the same words typed again while the first message is on its way', async () => {
    let answered!: () => void;
    const submit = vi.mocked(submitThreadMessage).getMockImplementation()!;
    vi.mocked(submitThreadMessage).mockImplementationOnce(async (...args) => {
      await new Promise<void>((resolve) => (answered = resolve));
      return submit(...args);
    });
    render(<SideChat {...props()} />);
    await ready();
    const box = screen.getByRole('textbox');
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() => expect(answered).toBeDefined());
    fireEvent.change(box, { target: { value: '' } });
    fireEvent.change(box, { target: { value: 'Why keep the files?' } });
    await act(async () => answered());
    await screen.findByRole('button', { name: 'Stop side chat' });
    expect(box).toHaveValue('Why keep the files?');
  });

  it('keeps an unsent draft for the return', async () => {
    const view = render(<SideChat {...props()} />);
    await ready();
    view.unmount();
    render(<SideChat {...props()} />);
    expect(screen.getByRole('textbox')).toHaveValue('Why keep the files?');
  });

  it('keeps a draft sent while preparing and sends it once the side chat is ready', async () => {
    let created!: (job: AgentJobApi) => void;
    vi.mocked(forkAgentJob).mockReturnValueOnce(new Promise((resolve) => (created = resolve)));
    render(<SideChat {...props()} />);
    pasteImage();
    expect(uploadAttachment).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Still preparing' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
    // Said as progress, not as an error that stays after the side chat opens.
    expect(
      await screen.findByText('Your message sends once the side chat is ready.'),
    ).toHaveAttribute('role', 'status');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('textbox')).toHaveValue('Still preparing');
    expect(submitThreadMessage).not.toHaveBeenCalled();
    // What the box holds when the side chat opens is what goes.
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Still preparing, now?' } });

    await act(async () => created(copied));

    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledExactlyOnceWith(
        'side',
        expect.objectContaining({ prompt: 'Still preparing, now?' }),
      ),
    );
    await waitFor(() => expect(screen.getByRole('textbox')).toHaveValue(''));
    expect(
      screen.queryByText(/Your message sends once the side chat is ready/),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says a message held while the main task runs waits for that, not that it is preparing', async () => {
    // The main task is still running: the side chat waits for it to finish.
    vi.mocked(getAgentJob).mockImplementation(async (id) => {
      if (id === anchor.id) return { ...anchor, state: 'running', conversation_state: 'running' };
      const job = page.jobs.find((job) => job.id === id);
      if (!job) throw new Error(`Unknown fixture job ${id}`);
      return job;
    });
    render(<SideChat {...props()} />);
    await screen.findByText('Waiting for the main task to finish…');
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Held while waiting' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
    expect(
      await screen.findByText('Your message sends once the side chat is ready.'),
    ).toHaveAttribute('role', 'status');
    expect(screen.getByText('Waiting for the main task to finish…')).toBeInTheDocument();
    expect(screen.queryByText(/Preparing side chat/)).not.toBeInTheDocument();
    expect(forkAgentJob).not.toHaveBeenCalled();
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('sends nothing held once the box is emptied or the side chat cannot open', async () => {
    let created!: (job: AgentJobApi) => void;
    vi.mocked(forkAgentJob).mockReturnValueOnce(new Promise((resolve) => (created = resolve)));
    const view = render(<SideChat {...props()} />);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Never mind' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
    await screen.findByText(/Your message sends once the side chat is ready/);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '' } });
    expect(
      screen.queryByText(/Your message sends once the side chat is ready/),
    ).not.toBeInTheDocument();
    await act(async () => created(copied));
    await ready();
    expect(submitThreadMessage).not.toHaveBeenCalled();
    view.unmount();

    localStorage.clear();
    let refused!: (cause: Error) => void;
    vi.mocked(forkAgentJob).mockReturnValueOnce(new Promise((_, reject) => (refused = reject)));
    render(<SideChat {...props()} tab={{ id: 'side-chat-2', number: 2 }} />);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Held' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
    await screen.findByText(/Your message sends once the side chat is ready/);
    await act(async () => refused(new Error('The host is gone')));
    expect(await screen.findByRole('alert')).toHaveTextContent('The host is gone');
    expect(
      screen.queryByText(/Your message sends once the side chat is ready/),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('textbox')).toHaveValue('Held');
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('holds a message sent before it is ready while its image uploads, and sends both then', async () => {
    let uploaded!: (attachment: AttachmentApi) => void;
    vi.mocked(uploadAttachment).mockReturnValueOnce(new Promise((resolve) => (uploaded = resolve)));
    const view = render(<SideChat {...props()} />);
    await ready();
    pasteImage();
    view.rerender(<SideChat {...props(false)} />);
    // Opened again, it reads its own conversation before it is ready.
    const thread = await getAgentJobThread('side-copy');
    let restored!: (answer: typeof thread) => void;
    vi.mocked(getAgentJobThread).mockReturnValueOnce(
      new Promise((resolve) => (restored = resolve)),
    );
    view.rerender(<SideChat {...props()} />);
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
    await screen.findByText(HELD);
    await act(async () => restored(thread));
    await screen.findByText('uploading…');
    expect(screen.getByText(HELD)).toBeInTheDocument();
    expect(submitThreadMessage).not.toHaveBeenCalled();

    await act(async () => uploaded({ id: 42 }));
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledExactlyOnceWith(
        'side',
        waitingBody('Why keep the files?', { model: 'model-a', attachment_ids: [42] }),
      ),
    );
    expect(screen.queryByText(HELD)).not.toBeInTheDocument();
  });

  it('holds a message sent before it is ready until its model can be used', async () => {
    const without = agentConfig({ ...offering(['model-b']) });
    const view = render(<SideChat {...props()} config={without} />);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Held message' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
    await screen.findByText(HELD);
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    await act(async () => {});
    expect(screen.getByText(HELD)).toBeInTheDocument();
    expect(submitThreadMessage).not.toHaveBeenCalled();

    view.rerender(<SideChat {...props()} />);
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledExactlyOnceWith(
        'side',
        expect.objectContaining({ prompt: 'Held message', model: 'model-a' }),
      ),
    );
    expect(screen.queryByText(HELD)).not.toBeInTheDocument();
  });

  it('says that the turn had ended before its Stop arrived, and shows how it ended', async () => {
    vi.mocked(cancelAgentJob).mockImplementation(async (id) => {
      page.jobs = page.jobs.map((job) =>
        job.id === id ? { ...job, state: 'succeeded', conversation_state: 'idle' } : job,
      );
      return { id, state: 'succeeded', cancel_requested: false };
    });
    // Its stream has not told the page yet, and never does.
    render(<SideChat {...props()} />);
    await send();
    fireEvent.click(screen.getByRole('button', { name: 'Stop side chat' }));
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith('This run had already ended. Nothing was stopped.'),
    );
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Stop side chat' })).not.toBeInTheDocument(),
    );
  });

  it('says that a message had already arrived on other choices, keeps the draft, and shows its turn', async () => {
    vi.mocked(submitThreadMessage).mockImplementationOnce(async () => {
      page.jobs.push(next);
      const made = { pending: { model: 'large', reasoning_effort: 'auto' }, job: null };
      throw new APIError('message_already_arrived', 'Arrived', 409, { made });
    });
    render(<SideChat {...props()} />);
    await send();
    expect(screen.getByRole('alert')).toHaveTextContent('had already arrived and runs on large.');
    expect(screen.getByRole('textbox')).toHaveValue('Why keep the files?');
  });
});
