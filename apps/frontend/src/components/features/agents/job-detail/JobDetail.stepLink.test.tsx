// @vitest-environment jsdom
import { answerQueue, did } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import { answer, call, text } from '@/test/trajectories';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { JobDetail } from './JobDetail';

answerQueue('job-a', 'succeeded', { mid_turn_input_supported: true });

const notify = vi.hoisted(() => vi.fn());
vi.mock('react-hot-toast', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-hot-toast')>();
  return { ...actual, default: Object.assign(notify, actual.default) };
});

const JOB = displayJob({ id: 'job-a', threadId: 'thread-a', title: 'Task thread-a' });

/** One assistant message and the call it made: the turn's steps 2 and 3. */
const MESSAGE = '#run-1/step-1:1';
const CALL = '#run-1/step-1:3';
const SPANS = answer(1, [
  text('Running the tests.'),
  call('Bash', { command: 'pytest -q' }, '2 passed'),
]);
const PAGE = did(JOB, SPANS);
/** While the page has read no more than the message. */
const READING = { ...did(JOB, SPANS.slice(0, 2)), loading: true };

afterEach(() => {
  cleanup();
  notify.mockClear();
});

const inspector = () => document.getElementById('job-inspector-pane')!;
const views = () => within(screen.getByRole('navigation', { name: 'Run views' }));
const at = (address: string) => window.history.replaceState(null, '', address);

describe('a step’s address', () => {
  it('opens the Trajectory with the step it names', async () => {
    at(`/job-a${CALL}`);
    render(<JobDetail {...PAGE} />);

    expect(await within(inspector()).findByRole('heading', { name: 'Bash' })).toBeInTheDocument();
    expect(views().getByRole('button', { name: 'trajectory' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    // The step list renders after the inspector, so wait for its row.
    expect(await screen.findByRole('button', { name: /pytest -q/ })).toHaveAttribute(
      'aria-current',
      'true',
    );
    expect(window.location.hash).toBe(CALL);
  });

  it('follows the step the reader selects, and goes when the details close', async () => {
    at('/job-a');
    render(<JobDetail {...PAGE} />);
    fireEvent.click(await views().findByRole('button', { name: 'trajectory' }));

    fireEvent.click(await screen.findByRole('button', { name: /pytest -q/ }));
    await waitFor(() => expect(window.location.hash).toBe(CALL));
    expect(window.location.pathname).toBe('/job-a');

    fireEvent.keyDown(document.body, { key: 'k' });
    await waitFor(() => expect(window.location.hash).toBe(MESSAGE));

    fireEvent.click(within(inspector()).getByRole('button', { name: 'Close details' }));
    await waitFor(() => expect(window.location.hash).toBe(''));
  });

  it('waits for a run the page has not read, unless the reader picks a step first', async () => {
    at(`/job-a${CALL}`);
    const view = render(<JobDetail {...READING} />);
    expect(await screen.findByRole('button', { name: /Running the tests/ })).toBeInTheDocument();
    expect(inspector()).toBeEmptyDOMElement();
    // The fragment stays while the step it names is on its way.
    expect(window.location.hash).toBe(CALL);

    view.rerender(<JobDetail {...PAGE} />);
    expect(await within(inspector()).findByRole('heading', { name: 'Bash' })).toBeInTheDocument();

    cleanup();
    at(`/job-a${CALL}`);
    const later = render(<JobDetail {...READING} />);
    fireEvent.click(await screen.findByRole('button', { name: /Running the tests/ }));
    await waitFor(() => expect(window.location.hash).toBe(MESSAGE));
    later.rerender(<JobDetail {...PAGE} />);
    expect(
      await within(inspector()).findByRole('heading', { name: 'Assistant message' }),
    ).toBeInTheDocument();
    expect(window.location.hash).toBe(MESSAGE);
  });

  it('is taken out, with a note, once the page has read every step and none is the one named', async () => {
    at('/job-a?view=1#run-1/step-1:9');
    const view = render(<JobDetail {...READING} />);
    expect(await screen.findByRole('button', { name: /Running the tests/ })).toBeInTheDocument();
    expect(window.location.hash).toBe('#run-1/step-1:9');
    expect(notify).not.toHaveBeenCalled();

    view.rerender(<JobDetail {...PAGE} />);
    await waitFor(() => expect(window.location.hash).toBe(''));
    expect(window.location.pathname + window.location.search).toBe('/job-a?view=1');
    expect(notify).toHaveBeenCalledWith('The linked step is not in this task.');
    expect(notify).toHaveBeenCalledTimes(1);
    expect(inspector()).toBeEmptyDOMElement();

    act(() => {
      at('/job-a#run-2/step-1:3');
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    });
    await waitFor(() => expect(window.location.hash).toBe(''));
    expect(notify).toHaveBeenCalledTimes(2);
  });

  it('opens a step when the reader edits the fragment of the open page', async () => {
    at('/job-a');
    render(<JobDetail {...PAGE} />);
    await screen.findByRole('navigation', { name: 'Run views' });

    act(() => {
      at(`/job-a${CALL}`);
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    });

    expect(await within(inspector()).findByRole('heading', { name: 'Bash' })).toBeInTheDocument();
  });

  it('is copied from the details', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    at(`/job-a?ref=mail${CALL}`);
    render(<JobDetail {...PAGE} />);

    fireEvent.click(await within(inspector()).findByRole('button', { name: 'Copy link to step' }));
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/job-a?ref=mail${CALL}`),
    );
  });
});

describe('a filter chip that hides the open step', () => {
  it('is named in the details, which can turn it off', async () => {
    at(`/job-a${CALL}`);
    render(<JobDetail {...PAGE} />);
    expect(await within(inspector()).findByRole('heading', { name: 'Bash' })).toBeInTheDocument();
    expect(within(inspector()).queryByRole('note')).not.toBeInTheDocument();

    const chips = within(screen.getByRole('group', { name: 'Show only' }));
    fireEvent.click(chips.getByRole('button', { name: /^Assistant/ }));
    expect(within(inspector()).getByRole('note')).toHaveTextContent(
      'This step does not match the Assistant filter.',
    );

    fireEvent.click(within(inspector()).getByRole('button', { name: 'Show all steps' }));
    expect(chips.getByRole('button', { name: /^Assistant/ })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    expect(within(inspector()).queryByRole('note')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /pytest -q/ })).toBeInTheDocument();
  });
});

describe('Escape with the Trajectory’s key list open', () => {
  it('closes the list, then the details', async () => {
    at(`/job-a${CALL}`);
    render(<JobDetail {...PAGE} />);
    const close = await within(inspector()).findByRole('button', { name: 'Close details' });
    await waitFor(() => expect(close).toHaveFocus());

    fireEvent.keyDown(close, { key: '?', shiftKey: true });
    const keys = screen.getByRole('dialog', { name: 'Keyboard shortcuts' });
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(keys).not.toBeInTheDocument();
    expect(within(inspector()).getByRole('heading', { name: 'Bash' })).toBeInTheDocument();

    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    await waitFor(() => expect(inspector()).toBeEmptyDOMElement());
  });
});
