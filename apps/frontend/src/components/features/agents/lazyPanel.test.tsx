// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { Component, type ComponentType, type ReactNode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { SKELETON_DELAY_MS } from '@/lib/useSkeleton';
import { lazyPanel } from './lazyPanel';

type Panel = ComponentType<{ name: string }>;

function Trajectory({ name }: { name: string }) {
  return <p>Steps of {name}</p>;
}

/** A panel whose code arrives, or fails to, when the test says. */
function panel() {
  const answers: { arrive: () => Promise<void>; fail: (cause: Error) => Promise<void> }[] = [];
  const load = vi.fn(
    () =>
      new Promise<Panel>((resolve, reject) => {
        answers.push({
          arrive: () => act(async () => resolve(Trajectory)),
          fail: (cause) => act(async () => reject(cause)),
        });
      }),
  );
  return { load, answers, Lazy: lazyPanel(load, 'conversationPage.loadingTrajectory') };
}

class Boundary extends Component<{ children: ReactNode }, { message: string | null }> {
  state = { message: null };
  static getDerivedStateFromError(error: Error) {
    return { message: error.message };
  }
  render() {
    return this.state.message ? <p role="alert">{this.state.message}</p> : this.props.children;
  }
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('draws code that is already here in its first render, with no loading state', async () => {
  const { load, answers, Lazy } = panel();
  Lazy.preload();
  await answers[0].arrive();

  const drawn: string[] = [];
  function Watch() {
    return (
      <div ref={(node) => void (node && drawn.push(node.textContent ?? ''))}>
        <Lazy name="job-1" />
      </div>
    );
  }
  render(<Watch />);
  expect(drawn).toEqual(['Steps of job-1']);
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(load).toHaveBeenCalledTimes(1);
});

it('draws code that arrives later as soon as it does, however long it has been loading', async () => {
  const { load, answers, Lazy } = panel();
  render(<Lazy name="job-1" />);
  const status = screen.getByRole('status');
  expect(status).toHaveTextContent('Loading trajectory…');
  // Said at once, and drawn only when the load is slow.
  expect(status).toHaveClass('opacity-0');
  act(() => void vi.advanceTimersByTime(SKELETON_DELAY_MS));
  expect(status).not.toHaveClass('opacity-0');

  // No timer runs here: the panel waits for none.
  await answers[0].arrive();
  expect(screen.getByText('Steps of job-1')).toBeInTheDocument();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(load).toHaveBeenCalledTimes(1);
});

it('shares the load that a preload began', async () => {
  const { load, answers, Lazy } = panel();
  Lazy.preload();
  render(<Lazy name="job-1" />);
  expect(load).toHaveBeenCalledTimes(1);
  await answers[0].arrive();
  expect(screen.getByText('Steps of job-1')).toBeInTheDocument();
});

it('asks again after a failed preload, and hands its own failure to the error boundary', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  const { load, answers, Lazy } = panel();
  Lazy.preload();
  await answers[0].fail(new Error('Preload failed'));

  const page = render(
    <Boundary>
      <Lazy name="job-1" />
    </Boundary>,
  );
  expect(load).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  await answers[1].fail(new Error('Load failed'));
  expect(screen.getByRole('alert')).toHaveTextContent('Load failed');

  page.unmount();
  render(<Lazy name="job-1" />);
  await answers[2].arrive();
  expect(screen.getByText('Steps of job-1')).toBeInTheDocument();
});
