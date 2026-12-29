// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { storedOnClock } from '@/test/storedEvents';
import { JobDetail } from './JobDetail';

answerQueue('job-a', 'succeeded', { mid_turn_input_supported: true });

const notify = vi.hoisted(() => vi.fn());
vi.mock('react-hot-toast', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-hot-toast')>();
  return { ...actual, default: Object.assign(notify, actual.default) };
});

const JOB = displayJob({
  id: 'job-a',
  threadId: 'thread-a',
  title: 'Task thread-a',
});

const stored = (id: number, type: string, payload: Record<string, unknown>) =>
  storedOnClock(id, type, payload, { job_id: 'job-a' });

/** One assistant message and the call it made: the turn's steps 2 and 3. */
const EVENTS = [
  stored(1, 'message', { text: 'Running the tests.', usage_id: 'msg_1' }),
  stored(2, 'tool_use', {
    id: 't1',
    name: 'Bash',
    input: { command: 'pytest -q' },
    usage_id: 'msg_1',
  }),
  stored(3, 'tool_result', { tool_use_id: 't1', content: '2 passed' }),
];

afterEach(() => {
  cleanup();
  notify.mockClear();
});

const inspector = () => document.getElementById('job-inspector-pane')!;
const views = () => within(screen.getByRole('navigation', { name: 'Run views' }));
const at = (address: string) => window.history.replaceState(null, '', address);

describe('a step’s address', () => {
  it('opens the Trajectory with the step it names', async () => {
    at('/job-a#run-1/step-tool:1:t1');
    render(<JobDetail job={JOB} events={EVENTS} threadJobs={[]} />);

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
    expect(window.location.hash).toBe('#run-1/step-tool:1:t1');
  });

  it('follows the step the reader selects, and goes when the details close', async () => {
    at('/job-a');
    render(<JobDetail job={JOB} events={EVENTS} threadJobs={[]} />);
    fireEvent.click(await views().findByRole('button', { name: 'trajectory' }));

    fireEvent.click(await screen.findByRole('button', { name: /pytest -q/ }));
    await waitFor(() => expect(window.location.hash).toBe('#run-1/step-tool:1:t1'));
    expect(window.location.pathname).toBe('/job-a');

    fireEvent.keyDown(document.body, { key: 'k' });
    await waitFor(() => expect(window.location.hash).toBe('#run-1/step-assistant:1:msg_1'));

    fireEvent.click(within(inspector()).getByRole('button', { name: 'Close details' }));
    await waitFor(() => expect(window.location.hash).toBe(''));
  });

  it('waits for a run the page has not read, unless the reader picks a step first', async () => {
    at('/job-a#run-1/step-tool:1:t1');
    const view = render(
      <JobDetail job={JOB} events={EVENTS.slice(0, 1)} threadJobs={[]} eventsLoading />,
    );
    expect(await screen.findByRole('button', { name: /Running the tests/ })).toBeInTheDocument();
    expect(inspector()).toBeEmptyDOMElement();
    // The fragment stays while the step it names is on its way.
    expect(window.location.hash).toBe('#run-1/step-tool:1:t1');

    view.rerender(<JobDetail job={JOB} events={EVENTS} threadJobs={[]} />);
    expect(await within(inspector()).findByRole('heading', { name: 'Bash' })).toBeInTheDocument();

    cleanup();
    at('/job-a#run-1/step-tool:1:t1');
    const later = render(
      <JobDetail job={JOB} events={EVENTS.slice(0, 1)} threadJobs={[]} eventsLoading />,
    );
    fireEvent.click(await screen.findByRole('button', { name: /Running the tests/ }));
    await waitFor(() => expect(window.location.hash).toBe('#run-1/step-assistant:1:msg_1'));
    later.rerender(<JobDetail job={JOB} events={EVENTS} threadJobs={[]} />);
    expect(
      await within(inspector()).findByRole('heading', { name: 'Assistant message' }),
    ).toBeInTheDocument();
    expect(window.location.hash).toBe('#run-1/step-assistant:1:msg_1');
  });

  it('is taken out, with a note, once the page has read every step and none is the one named', async () => {
    at('/job-a?view=1#run-1/step-tool:1:gone');
    const view = render(
      <JobDetail job={JOB} events={EVENTS.slice(0, 1)} threadJobs={[]} eventsLoading />,
    );
    expect(await screen.findByRole('button', { name: /Running the tests/ })).toBeInTheDocument();
    expect(window.location.hash).toBe('#run-1/step-tool:1:gone');
    expect(notify).not.toHaveBeenCalled();

    view.rerender(<JobDetail job={JOB} events={EVENTS} threadJobs={[]} />);
    await waitFor(() => expect(window.location.hash).toBe(''));
    expect(window.location.pathname + window.location.search).toBe('/job-a?view=1');
    expect(notify).toHaveBeenCalledWith('The linked step is not in this task.');
    expect(notify).toHaveBeenCalledTimes(1);
    expect(inspector()).toBeEmptyDOMElement();

    act(() => {
      at('/job-a#run-2/step-tool:1:t1');
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    });
    await waitFor(() => expect(window.location.hash).toBe(''));
    expect(notify).toHaveBeenCalledTimes(2);
  });

  it('opens a step when the reader edits the fragment of the open page', async () => {
    at('/job-a');
    render(<JobDetail job={JOB} events={EVENTS} threadJobs={[]} />);
    await screen.findByRole('navigation', { name: 'Run views' });

    act(() => {
      at('/job-a#run-1/step-tool:1:t1');
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    });

    expect(await within(inspector()).findByRole('heading', { name: 'Bash' })).toBeInTheDocument();
  });

  it('is copied from the details', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    at('/job-a?ref=mail#run-1/step-tool:1:t1');
    render(<JobDetail job={JOB} events={EVENTS} threadJobs={[]} />);

    fireEvent.click(await within(inspector()).findByRole('button', { name: 'Copy link to step' }));
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith(
        `${window.location.origin}/job-a?ref=mail#run-1/step-tool:1:t1`,
      ),
    );
  });
});

describe('a filter chip that hides the open step', () => {
  it('is named in the details, which can turn it off', async () => {
    at('/job-a#run-1/step-tool:1:t1');
    render(<JobDetail job={JOB} events={EVENTS} threadJobs={[]} />);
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
    at('/job-a#run-1/step-tool:1:t1');
    render(<JobDetail job={JOB} events={EVENTS} threadJobs={[]} />);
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
