// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  cancelPreTaskSignIn,
  completePreTaskSignIn,
  startPreTaskSignIn,
  streamPreTaskSignIn,
} from '@/lib/api/preTaskSignIn';
import { notifyKeptSignInsChanged } from '@/lib/api/subscriptionSignInEvents';
import { newsForNimbo, newsShown } from '@/components/features/profile/nimboNews';
import { PreTaskSignInDialog } from './PreTaskSignInDialog';

vi.mock('@/lib/api/preTaskSignIn', () => ({
  startPreTaskSignIn: vi.fn(),
  streamPreTaskSignIn: vi.fn(),
  sendPreTaskSignInInput: vi.fn(),
  completePreTaskSignIn: vi.fn(),
  cancelPreTaskSignIn: vi.fn(),
}));

vi.mock('@/lib/api/subscriptionSignInEvents', () => ({
  notifyKeptSignInsChanged: vi.fn(),
}));

beforeEach(() => {
  newsShown();
  vi.mocked(startPreTaskSignIn).mockReset();
  vi.mocked(streamPreTaskSignIn).mockReset();
  vi.mocked(completePreTaskSignIn).mockReset();
  vi.mocked(cancelPreTaskSignIn).mockReset().mockResolvedValue();
  vi.mocked(notifyKeptSignInsChanged).mockReset();
});

afterEach(() => cleanup());

describe('PreTaskSignInDialog', () => {
  it('renders extracted device code, opens verification URL, and saves kept sign-in on exit 0', async () => {
    vi.mocked(startPreTaskSignIn).mockResolvedValue({
      id: 'sgn_1',
      runtime: 'grok',
      state: 'running',
      rows: 24,
      cols: 80,
      last_seq: 0,
    });
    let finishStream!: () => void;
    vi.mocked(streamPreTaskSignIn).mockImplementation(async (_runtime, _id, handlers) => {
      handlers.onOutput('Open https://accounts.x.ai/device and enter code ABCD-1234\n');
      await new Promise<void>((resolve) => {
        finishStream = () => {
          handlers.onExit(0);
          resolve();
        };
      });
    });
    vi.mocked(completePreTaskSignIn).mockResolvedValue({ kept: true });
    const onSignedIn = vi.fn();

    render(
      <PreTaskSignInDialog
        target={{ runtime: 'grok', agent: 'Grok Build', account: 'Grok' }}
        onClose={vi.fn()}
        onSignedIn={onSignedIn}
      />,
    );

    expect(await screen.findByTestId('guided-device-code')).toHaveTextContent('ABCD-1234');
    expect(screen.getByRole('button', { name: /Copy code & open Grok/ })).toBeVisible();

    finishStream();
    await waitFor(() => expect(completePreTaskSignIn).toHaveBeenCalledWith('grok', 'sgn_1'));
    expect(notifyKeptSignInsChanged).toHaveBeenCalledOnce();
    expect(onSignedIn).toHaveBeenCalledWith('grok');
    expect(await screen.findByText('Signed in to Grok')).toBeVisible();
    // Nimbo is behind the dialog, and hears of it once that has gone.
    expect(newsForNimbo()).toBeNull();
    cleanup();
    expect(newsForNimbo()).toEqual({ kind: 'plan', runtime: 'grok', account: 'Grok' });
  });

  it('cancels the disposable host session when closed before completion', async () => {
    vi.mocked(startPreTaskSignIn).mockResolvedValue({
      id: 'sgn_2',
      runtime: 'codex',
      state: 'running',
      rows: 24,
      cols: 80,
      last_seq: 0,
    });
    vi.mocked(streamPreTaskSignIn).mockImplementation(
      async (_runtime, _id, handlers) =>
        new Promise<void>(() => {
          handlers.onOutput('Open https://auth.openai.com/device and enter code WXYZ-5678\n');
        }),
    );
    const onClose = vi.fn();

    render(
      <PreTaskSignInDialog
        target={{ runtime: 'codex', agent: 'Codex', account: 'ChatGPT' }}
        onClose={onClose}
      />,
    );

    expect(await screen.findByTestId('guided-device-code')).toHaveTextContent('WXYZ-5678');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(cancelPreTaskSignIn).toHaveBeenCalledWith('codex', 'sgn_2');
    expect(onClose).toHaveBeenCalledOnce();
    cleanup();
    expect(newsForNimbo()).toBeNull();
  });

  it('cancels the disposable host session immediately when the CLI exits non-zero', async () => {
    vi.mocked(startPreTaskSignIn).mockResolvedValue({
      id: 'sgn_3',
      runtime: 'grok',
      state: 'running',
      rows: 24,
      cols: 80,
      last_seq: 0,
    });
    vi.mocked(streamPreTaskSignIn).mockImplementation(async (_runtime, _id, handlers) => {
      handlers.onExit(1);
    });

    render(
      <PreTaskSignInDialog
        target={{ runtime: 'grok', agent: 'Grok Build', account: 'Grok' }}
        onClose={vi.fn()}
      />,
    );

    await waitFor(() => expect(cancelPreTaskSignIn).toHaveBeenCalledWith('grok', 'sgn_3'));
    expect(completePreTaskSignIn).not.toHaveBeenCalled();
    cleanup();
    expect(newsForNimbo()).toBeNull();
  });

  const session = { runtime: 'codex', state: 'running', rows: 24, cols: 80, last_seq: 0 };
  const leave = (persisted: boolean) => {
    const event = new Event('pagehide') as PageTransitionEvent;
    Object.defineProperty(event, 'persisted', { value: persisted });
    fireEvent(window, event);
  };
  const show = () =>
    render(
      <PreTaskSignInDialog
        target={{ runtime: 'codex', agent: 'Codex', account: 'ChatGPT' }}
        onClose={vi.fn()}
      />,
    );

  it('cancels when its page goes away for good, and not when it is kept for Back', async () => {
    vi.mocked(startPreTaskSignIn).mockResolvedValue({ ...session, id: 'sgn_4' });
    vi.mocked(streamPreTaskSignIn).mockImplementation(async (_runtime, _id, handlers) => {
      handlers.onOutput('Open https://auth.openai.com/device and enter code WXYZ-5678\n');
      await new Promise<void>(() => {});
    });
    show();
    await screen.findByTestId('guided-device-code');
    leave(true);
    expect(cancelPreTaskSignIn).not.toHaveBeenCalled();
    leave(false);
    expect(cancelPreTaskSignIn).toHaveBeenCalledExactlyOnceWith('codex', 'sgn_4');
  });

  it('leaves a finished sign-in to the server while it is stored, and cancels it if that fails', async () => {
    vi.mocked(startPreTaskSignIn).mockResolvedValue({ ...session, id: 'sgn_5' });
    vi.mocked(streamPreTaskSignIn).mockImplementation(async (_runtime, _id, handlers) => {
      handlers.onExit(0);
    });
    let refuse!: (cause: Error) => void;
    vi.mocked(completePreTaskSignIn).mockImplementation(
      () => new Promise((_resolve, reject) => (refuse = reject)),
    );
    show();
    await waitFor(() => expect(completePreTaskSignIn).toHaveBeenCalled());
    leave(false);
    expect(cancelPreTaskSignIn).not.toHaveBeenCalled();
    refuse(new Error('refused'));
    await waitFor(() => expect(cancelPreTaskSignIn).toHaveBeenCalledWith('codex', 'sgn_5'));
  });
});
