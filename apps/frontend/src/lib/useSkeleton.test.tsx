// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  SKELETON_DELAY_MS,
  SKELETON_HOLD_MS,
  TASK_SKELETON_DELAY_MS,
  useSkeleton,
} from './useSkeleton';
import { UI_DURATION_EXIT_MS } from './motion';

function Probe({ loading, id, delay }: { loading: boolean; id: string; delay?: number }) {
  const { phase, carried } = useSkeleton(loading, id, delay);
  return <output>{carried ? `${phase} carried` : phase}</output>;
}
const said = () => screen.getByRole('status').textContent;
const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

describe('useSkeleton', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    // jsdom runs no Web Animations; the hook asks only whether they exist.
    document.documentElement.animate = vi.fn();
  });
  afterEach(async () => {
    cleanup();
    await vi.runAllTimersAsync();
    vi.useRealTimers();
    delete (document.documentElement as Partial<HTMLElement>).animate;
  });

  it('draws nothing for a load that answers at once', async () => {
    const view = render(<Probe loading id="a" />);
    await pass(SKELETON_DELAY_MS - 1);
    expect(said()).toBe('waiting');
    view.rerender(<Probe loading={false} id="a" />);
    expect(said()).toBe('gone');
    await pass(1000);
    expect(said()).toBe('gone');
  });

  it('waits as long as it is told to', async () => {
    render(<Probe loading id="a" delay={TASK_SKELETON_DELAY_MS} />);
    await pass(TASK_SKELETON_DELAY_MS - 1);
    expect(said()).toBe('waiting');
    await pass(1);
    expect(said()).toBe('shown');
  });

  it('holds an outline that is shown, then fades it out', async () => {
    const view = render(<Probe loading id="a" />);
    await pass(SKELETON_DELAY_MS);
    expect(said()).toBe('shown');
    view.rerender(<Probe loading={false} id="a" />);
    await pass(SKELETON_HOLD_MS - 1);
    expect(said()).toBe('shown');
    await pass(1);
    expect(said()).toBe('leaving');
    await pass(UI_DURATION_EXIT_MS);
    expect(said()).toBe('gone');
  });

  it('does not hold an outline that has already been up that long', async () => {
    const view = render(<Probe loading id="a" />);
    await pass(SKELETON_DELAY_MS + SKELETON_HOLD_MS);
    view.rerender(<Probe loading={false} id="a" />);
    await pass(0);
    expect(said()).toBe('leaving');
  });

  it('starts the wait over for something else', async () => {
    const view = render(<Probe loading id="a" />);
    await pass(SKELETON_DELAY_MS);
    view.rerender(<Probe loading id="b" />);
    expect(said()).toBe('waiting');
    view.rerender(<Probe loading={false} id="c" />);
    expect(said()).toBe('gone');
  });

  it('goes on where the page it replaces had got to', async () => {
    const view = render(<Probe key="1" loading id="a" />);
    await pass(100);
    view.rerender(<Probe key="2" loading id="a" />);
    expect(said()).toBe('waiting');
    await pass(SKELETON_DELAY_MS - 100);
    expect(said()).toBe('shown');
    view.rerender(<Probe key="3" loading id="a" />);
    expect(said()).toBe('shown carried');
  });

  it('gives a section that opens later a wait of its own', async () => {
    const page = (rest: React.ReactNode, loading = false) => (
      <>
        <Probe loading={loading} id="a" />
        {rest}
      </>
    );
    const view = render(page(null, true));
    // Answered before an outline was due, and then after one was drawn.
    for (const wait of [50, SKELETON_DELAY_MS]) {
      view.rerender(page(null, true));
      await pass(wait);
      view.rerender(page(null));
      await pass(1000);
      view.rerender(page(<Probe loading id="a" />));
      const late = () => screen.getAllByRole('status')[1].textContent;
      await pass(SKELETON_DELAY_MS - 1);
      expect(late()).toBe('waiting');
      await pass(1);
      expect(late()).toBe('shown');
      view.rerender(page(null));
    }
  });

  it('hands its outline to the sections that take its place', async () => {
    const view = render(<Probe loading id="a" />);
    await pass(SKELETON_DELAY_MS);
    view.rerender(
      <>
        <Probe loading={false} id="a" />
        <Probe loading id="a" />
        <Probe loading id="a" />
      </>,
    );
    const phases = screen.getAllByRole('status').map((status) => status.textContent);
    expect(phases.slice(1)).toEqual(['shown carried', 'shown carried']);
  });

  it('forgets the outline of a page that was left', async () => {
    const view = render(<Probe loading id="a" />);
    await pass(SKELETON_DELAY_MS);
    view.unmount();
    await pass(0);
    render(<Probe loading id="a" />);
    expect(said()).toBe('waiting');
  });

  it('forgets the outline of a part that was left while the page stays', async () => {
    const page = (part: React.ReactNode) => (
      <>
        <Probe loading={false} id="page" />
        {part}
      </>
    );
    const part = () => screen.getAllByRole('status')[1].textContent;
    const view = render(page(<Probe loading id="a" />));
    await pass(SKELETON_DELAY_MS);
    expect(part()).toBe('shown');
    view.rerender(page(null));
    await pass(1000);
    view.rerender(page(<Probe loading id="a" />));
    expect(part()).toBe('waiting');
  });

  it('holds nothing where the browser cannot fade', async () => {
    delete (document.documentElement as Partial<HTMLElement>).animate;
    const view = render(<Probe loading id="a" />);
    await pass(SKELETON_DELAY_MS);
    view.rerender(<Probe loading={false} id="a" />);
    expect(said()).toBe('gone');
  });
});
