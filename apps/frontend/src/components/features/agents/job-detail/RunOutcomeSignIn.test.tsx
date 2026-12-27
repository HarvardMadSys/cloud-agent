// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { RUNNING_JOB } from '@/test/agentJobs';

import { toDisplayJob } from '../adapt/jobAdapter';
import { OutcomeCard, type OutcomeSignIn } from './RunOutcome';

const DETAIL =
  "Codex is not signed in to ChatGPT in this chat. Open this chat's Terminal tab, choose " +
  'Sign in to ChatGPT, finish signing in there, and send your message again. A sign-in ' +
  "lasts while this chat's sandbox runs. (subscription_sign_in_required)";

const FAILED = toDisplayJob(
  {
    ...RUNNING_JOB,
    runtime: 'codex',
    state: 'failed',
    conversation_state: 'failed',
    detail: DETAIL,
  },
  {},
);

function signIn(resend: OutcomeSignIn['resend']): OutcomeSignIn {
  return { agent: 'Codex', account: 'ChatGPT', resend, onSignIn: vi.fn() };
}

afterEach(() => {
  cleanup();
});

describe('the card of a turn that waits for a sign-in', () => {
  const waiting = (turn_no: number) =>
    toDisplayJob({ ...RUNNING_JOB, runtime: 'codex', turn_no, waiting_for_sign_in: true }, {});

  it.each([1, 2])('offers it on turn %i, and says the message runs once signed in', (turnNo) => {
    const offer: OutcomeSignIn = { ...signIn('manual'), waiting: true };
    render(<OutcomeCard job={waiting(turnNo)} onOpenDiff={vi.fn()} signIn={offer} />);
    expect(screen.getByText('Sign in to ChatGPT to start Codex')).toBeInTheDocument();
    expect(screen.getByText(/your message runs as soon as you are signed in/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Sign in to ChatGPT' }));
    expect(offer.onSignIn).toHaveBeenCalledOnce();
  });

  it('is gone once the turn goes on', () => {
    render(<OutcomeCard job={toDisplayJob(RUNNING_JOB, {})} onOpenDiff={vi.fn()} />);
    expect(screen.queryByRole('button', { name: /Sign in/ })).not.toBeInTheDocument();
  });
});

describe('the card of a turn that failed for want of a sign-in', () => {
  it('starts a chat with the sign-in, and says the message runs once signed in', () => {
    const offer = signIn('auto');
    render(<OutcomeCard job={FAILED} onOpenDiff={vi.fn()} signIn={offer} />);
    expect(screen.getByText('Sign in to ChatGPT to start Codex')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Finish signing in in the Terminal tab: your message runs as soon as you are signed in.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText('Run failed')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Sign in to ChatGPT' }));
    expect(offer.onSignIn).toHaveBeenCalledOnce();
  });

  it('offers the sign-in on a later turn, and says the message goes again by itself', () => {
    const offer = signIn('auto');
    const later = toDisplayJob(
      {
        ...RUNNING_JOB,
        runtime: 'codex',
        turn_no: 2,
        state: 'failed',
        conversation_state: 'failed',
        detail: DETAIL,
      },
      {},
    );
    render(<OutcomeCard job={later} onOpenDiff={vi.fn()} signIn={offer} />);
    expect(screen.getByText('Codex is not signed in to ChatGPT in this task')).toBeInTheDocument();
    expect(
      screen.getByText('Sign in, and your message is sent again once you are signed in.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('Run failed')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Sign in to ChatGPT' }));
    expect(offer.onSignIn).toHaveBeenCalledOnce();
  });

  it.each([1, 2])(
    'says what the agent said when its sign-in was refused, on turn %i',
    (turn_no) => {
      const detail =
        'ChatGPT did not accept the sign-in that Codex uses in this chat. Codex says: “Your access ' +
        'token could not be refreshed.” Send your message again. (subscription_sign_in_required)';
      const refused = toDisplayJob(
        { ...RUNNING_JOB, runtime: 'codex', turn_no, state: 'failed', detail },
        {},
      );
      render(<OutcomeCard job={refused} onOpenDiff={vi.fn()} signIn={signIn('auto')} />);
      expect(
        screen.getByText('ChatGPT did not accept the sign-in Codex uses in this task'),
      ).toBeInTheDocument();
      expect(
        screen.getByText(/^Your access token could not be refreshed\. This may pass/),
      ).toBeVisible();
      expect(
        screen.getByText('Sign in, and your message is sent again once you are signed in.'),
      ).toBeInTheDocument();
    },
  );

  it('sends the message again from the card when the refusal may pass', () => {
    const run = vi.fn();
    const recovery = { retry: { run, blocked: null, busy: false } };
    const card = (next: string) => {
      const detail =
        'Claude did not accept the sign-in that Claude Code uses in this chat. Claude Code says: ' +
        `“Refused.” ${next} (subscription_sign_in_required)`;
      const job = toDisplayJob({ ...RUNNING_JOB, state: 'failed', detail }, {});
      return (
        <OutcomeCard job={job} onOpenDiff={vi.fn()} signIn={signIn('auto')} recovery={recovery} />
      );
    };
    const { rerender } = render(card('Send your message again.'));
    fireEvent.click(screen.getByRole('button', { name: 'Send again' }));
    expect(run).toHaveBeenCalledOnce();
    // Only a new sign-in helps one that is over.
    rerender(card("Open this chat's Terminal tab."));
    expect(screen.getByText('Refused.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Send again' })).not.toBeInTheDocument();
  });

  it('leaves a message it cannot send again to its owner', () => {
    render(<OutcomeCard job={FAILED} onOpenDiff={vi.fn()} signIn={signIn('manual')} />);
    expect(screen.getByText('Sign in, then send your message again.')).toBeInTheDocument();
  });

  it('asks for a message’s files to be attached again', () => {
    render(<OutcomeCard job={FAILED} onOpenDiff={vi.fn()} signIn={signIn('files')} />);
    expect(
      screen.getByText('Sign in, then send your message again, attaching its files again.'),
    ).toBeInTheDocument();
  });

  it('shows the runner’s own words where this chat offers no sign-in', () => {
    render(<OutcomeCard job={FAILED} onOpenDiff={vi.fn()} />);
    expect(screen.getByText('Run failed')).toBeInTheDocument();
    expect(screen.getByText(DETAIL)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Sign in/ })).not.toBeInTheDocument();
  });

  it('is not offered on a turn that failed for another reason', () => {
    const other = toDisplayJob(
      { ...RUNNING_JOB, state: 'failed', conversation_state: 'failed', detail: 'agent exited 1' },
      {},
    );
    render(<OutcomeCard job={other} onOpenDiff={vi.fn()} signIn={signIn('auto')} />);
    expect(screen.getByText('Run failed')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Sign in/ })).not.toBeInTheDocument();
  });
});
