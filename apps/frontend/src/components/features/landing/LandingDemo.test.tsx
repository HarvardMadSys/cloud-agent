// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render } from '@testing-library/react';
import { createRef, useMemo, type MutableRefObject } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { askReplay, LandingDemo, type DemoReplay } from './LandingDemo';

// "See it work" is in the server's HTML, so it can be pressed before the demo
// it plays is there (#1678). Such a press is kept, and played once it is.

const replays = vi.hoisted(() => ({ count: 0 }));

// The real player, counting the replays the hero's button asks of it.
vi.mock('./useDemoPlayer', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./useDemoPlayer')>();
  return {
    ...actual,
    useDemoPlayer(calm: boolean) {
      const demo = actual.useDemoPlayer(calm);
      const player = useMemo(
        () => ({
          ...demo.player,
          replay: () => {
            replays.count += 1;
            return demo.player.replay();
          },
        }),
        [demo.player],
      );
      return { ...demo, player };
    },
  };
});

function hero(): MutableRefObject<DemoReplay> {
  const replay = createRef<DemoReplay>() as MutableRefObject<DemoReplay>;
  replay.current = { run: null, asked: false };
  return replay;
}

beforeEach(() => {
  vi.useFakeTimers();
  replays.count = 0;
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('"See it work" and the demo', () => {
  it('keeps a press made before the demo is there, and plays it once the demo is', async () => {
    const replay = hero();
    askReplay(replay.current);
    expect(replay.current.asked).toBe(true);
    expect(replays.count).toBe(0);

    render(<LandingDemo replay={replay} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(replays.count).toBe(1);
    expect(replay.current.asked).toBe(false);

    // Played once only; the next press plays it again, at once.
    askReplay(replay.current);
    expect(replays.count).toBe(2);
    expect(replay.current.asked).toBe(false);
  });

  it('plays nothing extra when the demo enters without a press', async () => {
    const replay = hero();
    render(<LandingDemo replay={replay} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(replays.count).toBe(0);
    expect(replay.current.run).toEqual(expect.any(Function));
  });

  it('keeps a press again once the demo has gone', () => {
    const replay = hero();
    const view = render(<LandingDemo replay={replay} />);
    view.unmount();
    expect(replay.current.run).toBeNull();

    askReplay(replay.current);
    expect(replays.count).toBe(0);
    expect(replay.current.asked).toBe(true);
  });
});
