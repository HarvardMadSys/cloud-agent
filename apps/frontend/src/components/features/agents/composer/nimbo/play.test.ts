import { describe, expect, it } from 'vitest';
import {
  BOUNCES_MOST,
  FLIGHT_MOST_MS,
  flightPath,
  flingVelocity,
  shakeDetector,
  type Sample,
} from './play';

/** Where it is every 16 ms on a straight way at `speed` px/ms, up to `until`. */
const carried = (speed: number, until = 160): Sample[] =>
  Array.from({ length: until / 16 + 1 }, (_, step) => ({
    at: step * 16,
    x: step * 16 * speed,
    y: 0,
  }));

describe('flingVelocity', () => {
  it('is the speed of the last moments in the hand', () => {
    const velocity = flingVelocity(carried(1.5), 164);
    expect(velocity?.x).toBeCloseTo(1.5, 1);
    expect(velocity?.y).toBeCloseTo(0, 5);
  });

  it('is none for a slow release', () => {
    expect(flingVelocity(carried(0.6), 164)).toBeNull();
    expect(flingVelocity(carried(0.85), 164)).toBeNull();
    expect(flingVelocity(carried(0.95), 164)).not.toBeNull();
  });

  it('is none for a hand that stopped before it opened', () => {
    expect(flingVelocity(carried(2), 160 + 120)).toBeNull();
    expect(flingVelocity(carried(2), 160 + 60)).toBeNull();
  });

  it('is none for a single place, and for no place', () => {
    expect(flingVelocity([{ at: 100, x: 400, y: 0 }], 101)).toBeNull();
    expect(flingVelocity([], 0)).toBeNull();
  });

  it('counts only the end of a way that turned', () => {
    // Fast to the right, then slowly back: the throw is the slow part.
    const turned = [...carried(2), ...carried(-0.3).map((s) => ({ ...s, at: s.at + 176 }))];
    expect(flingVelocity(turned, 340)).toBeNull();
  });

  it('is no faster than a cloud flies', () => {
    const velocity = flingVelocity(carried(30), 164)!;
    expect(Math.hypot(velocity.x, velocity.y)).toBeLessThanOrEqual(3.6001);
  });
});

describe('flightPath', () => {
  const room = { left: -600, right: 80, top: -200, bottom: 300 };

  it.each([
    [3.6, 0],
    [-3.6, 2],
    [2, -3],
    [-1, 0.2],
    [0, 3.6],
    [2.6, 2.6],
  ])('stays in its room, thrown at %f, %f', (x, y) => {
    const frames = flightPath({ x: -100, y: 40 }, { x, y }, room);
    for (const frame of frames) {
      expect(frame.x).toBeGreaterThanOrEqual(room.left);
      expect(frame.x).toBeLessThanOrEqual(room.right);
      expect(frame.y).toBeGreaterThanOrEqual(room.top);
      expect(frame.y).toBeLessThanOrEqual(room.bottom);
    }
    expect(frames.filter(({ hits }) => hits).length).toBeLessThanOrEqual(BOUNCES_MOST);
    expect((frames.length - 1) * (1_000 / 60)).toBeLessThanOrEqual(FLIGHT_MOST_MS + 1);
  });

  it('turns back at an edge, with less speed', () => {
    const frames = flightPath({ x: 0, y: 0 }, { x: 3, y: 0 }, room);
    const hit = frames.findIndex(({ hits }) => hits === 'side');
    expect(hit).toBeGreaterThan(0);
    expect(frames[hit]!.x).toBe(room.right);
    expect(frames[hit + 1]!.x).toBeLessThan(room.right);
    expect(Math.abs(frames[hit + 1]!.speed)).toBeLessThan(Math.abs(frames[hit - 1]!.speed));
  });

  it('ends at the fifth edge in a room too small to fly in', () => {
    const small = { left: -10, right: 10, top: -10, bottom: 10 };
    const frames = flightPath({ x: 0, y: 0 }, { x: 3.6, y: 0.4 }, small);
    expect(frames.filter(({ hits }) => hits).length).toBe(BOUNCES_MOST);
    expect(frames.length).toBeLessThan(20);
  });

  it('slows to a stop in open air', () => {
    const open = { left: -5_000, right: 5_000, top: -5_000, bottom: 5_000 };
    const frames = flightPath({ x: 0, y: 0 }, { x: 1, y: 0 }, open);
    const [last, before] = [frames[frames.length - 1]!, frames[frames.length - 2]!];
    expect(last.x - before.x).toBeLessThan(1.5);
    expect(last.x).toBeGreaterThan(300);
  });

  it('sets off from inside the room when let go at its edge', () => {
    const frames = flightPath({ x: 90, y: 0 }, { x: 0, y: 2 }, room);
    expect(frames[0]).toMatchObject({ x: 90, y: 0 });
    expect(frames[1]!.x).toBe(room.right);
    expect(frames[1]!.hits).toBeUndefined();
  });
});

describe('shakeDetector', () => {
  /** The hand goes `far` to and fro, a turn every `ms`, and tells whether that shook it. */
  function shake(turns: number, ms: number, far = 60): boolean {
    const shaken = shakeDetector();
    let dizzy = false;
    let at = 0;
    for (let turn = 0; turn <= turns; turn += 1) {
      for (let step = 1; step <= 4; step += 1) {
        at += ms / 4;
        const along = (step / 4) * far;
        dizzy = shaken({ at, x: turn % 2 ? far - along : along, y: 0 }) || dizzy;
      }
    }
    return dizzy;
  }

  it('is shaken by six quick turns', () => {
    expect(shake(6, 120)).toBe(true);
    expect(shake(6, 240)).toBe(true);
  });

  it('is not shaken by fewer turns', () => {
    expect(shake(5, 120)).toBe(false);
  });

  it('is not shaken by a slow drag back and forth', () => {
    expect(shake(12, 400)).toBe(false);
  });

  it('is not shaken by a trembling hand', () => {
    expect(shake(30, 30, 6)).toBe(false);
  });

  it('counts turns up and down as well', () => {
    const shaken = shakeDetector();
    let dizzy = false;
    for (let turn = 0; turn < 8; turn += 1) {
      dizzy = shaken({ at: turn * 100, x: 0, y: turn % 2 ? 50 : 0 }) || dizzy;
    }
    expect(dizzy).toBe(true);
  });
});
