import {
  motionAllowed,
  UI_DURATION_GENTLE_MS,
  UI_EASE,
  UI_SPRING_SMOOTH,
  UI_SPRING_SNAPPY,
} from '@/lib/motion';
import { scrollerOf } from '@/lib/geometry';
import type { NimboExtras, NimboMood } from './NimboArt';
import { reactionArt } from './reactionArt';
import { playTrick } from './tricks';
import { playCame } from './useNimbo';

// What Nimbo does under the pointer: it is stroked, picked up, flung, shaken dizzy, tickled and
// spun. Not part of the page's first load: this file comes with Nimbo's reactions, soon after the
// page, or else at the first touch (`useNimbo.ts`), and until then a poke shows on its face alone.

/** A press that moves this far picks it up. */
const PICKED_UP_PX = 6;
/** This many turns of the pointer over it, each within `STROKE_GAP_MS`, are a stroke. */
const TURNS_TO_STROKE = 3;
const STROKE_GAP_MS = 500;

/** The speed of its last moments in the hand is read over this long. */
export const FLING_WINDOW_MS = 80;
/** Let go faster than this, in px/ms, it flies. */
export const FLING_SPEED = 0.9;
const FASTEST = 3.6;
export const FLIGHT_MOST_MS = 1_600;
export const BOUNCES_MOST = 4;
/** What a bounce keeps of its speed. */
const BOUNCE_KEEPS = 0.62;
/** Its speed falls to 1/e in this long: a cloud, not a ball. */
const AIR_MS = 520;
const TOO_SLOW = 0.06;
const FRAME_MS = 1_000 / 60;
/** A squash and the lean of its flight never reach past its room by more than this. */
const CLEAR_PX = 6;

/** This many turns of the hand within `SHAKE_WITHIN_MS` make it dizzy. */
export const TURNS_TO_DIZZY = 6;
export const SHAKE_WITHIN_MS = 1_500;
/** A turn counts after this much way, so a trembling hand is no shake. */
const TURN_PX = 10;
export const DIZZY_MS = 2_600;

/** Two pokes this close are a double-click. */
export const DOUBLE_POKE_MS = 280;
/** A press that stays this long without moving tickles it. */
export const TICKLE_AFTER_MS = 550;
export const TICKLE_MOST_MS = 3_000;
const GLAD_MS = 1_800;

export interface Sample {
  at: number;
  x: number;
  y: number;
}

export interface Room {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

/**
 * How fast it moves as it is let go at `now`, in px/ms, from where it was over the last
 * `FLING_WINDOW_MS`. Null when it rested in the hand or moved too slowly to fly.
 */
export function flingVelocity(samples: Sample[], now: number): { x: number; y: number } | null {
  const recent = samples.filter(({ at }) => now - at <= FLING_WINDOW_MS);
  const [first, last] = [recent[0], recent[recent.length - 1]];
  // One place tells no speed, and a hand that stopped before it opened throws nothing.
  if (!first || !last || first === last || now - last.at > FLING_WINDOW_MS / 2) return null;
  const ms = Math.max(last.at - first.at, FRAME_MS);
  const [x, y] = [(last.x - first.x) / ms, (last.y - first.y) / ms];
  const speed = Math.hypot(x, y);
  if (speed < FLING_SPEED) return null;
  const kept = Math.min(speed, FASTEST) / speed;
  return { x: x * kept, y: y * kept };
}

export interface FlightFrame {
  x: number;
  y: number;
  /** Set where it meets an edge: the side it is pressed against. */
  hits?: 'side' | 'level';
  /** How fast it goes sideways, for its lean. */
  speed: number;
}

/**
 * Its way through `room` from `from` with `velocity`, one place for each frame. It slows in the
 * air, loses speed at each edge, and ends when it is slow, after `FLIGHT_MOST_MS`, or where it
 * would bounce for the fifth time.
 */
export function flightPath(
  from: { x: number; y: number },
  velocity: { x: number; y: number },
  room: Room,
): FlightFrame[] {
  const within = (value: number, least: number, most: number) =>
    Math.max(Math.min(least, most), Math.min(Math.max(least, most), value));
  let [vx, vy] = [velocity.x, velocity.y];
  let bounces = 0;
  const frames: FlightFrame[] = [{ ...from, speed: vx }];
  // Let go right at an edge, it sets off from just inside it.
  let x = within(from.x, room.left, room.right);
  let y = within(from.y, room.top, room.bottom);
  const slows = Math.exp(-FRAME_MS / AIR_MS);
  for (let ms = FRAME_MS; ms <= FLIGHT_MOST_MS; ms += FRAME_MS) {
    x += vx * FRAME_MS;
    y += vy * FRAME_MS;
    let hits: FlightFrame['hits'];
    if (x < room.left || x > room.right) {
      x = within(x, room.left, room.right);
      vx = -vx * BOUNCE_KEEPS;
      hits = 'side';
    }
    if (y < room.top || y > room.bottom) {
      y = within(y, room.top, room.bottom);
      vy = -vy * BOUNCE_KEEPS;
      hits ??= 'level';
    }
    if (hits) bounces += 1;
    if (bounces > BOUNCES_MOST) {
      frames.push({ x, y, speed: 0 });
      break;
    }
    vx *= slows;
    vy *= slows;
    frames.push({ x, y, hits, speed: vx });
    if (Math.hypot(vx, vy) < TOO_SLOW) break;
  }
  return frames;
}

/** Counts the turns of a hand along one line, each after `TURN_PX` of way. */
function turnCounter() {
  let [anchor, way] = [0, 0];
  let started = false;
  return (value: number): boolean => {
    if (!started) {
      started = true;
      anchor = value;
      return false;
    }
    const moved = value - anchor;
    // Further the same way moves the far end along; back by enough is a turn.
    if (way === 0 || Math.sign(moved) === way) {
      if (way === 0 && Math.abs(moved) < TURN_PX) return false;
      way = way || Math.sign(moved);
      anchor = value;
      return false;
    }
    if (Math.abs(moved) < TURN_PX) return false;
    way = -way;
    anchor = value;
    return true;
  };
}

/** Told each place it is carried to, answers true once the hand has shaken it. */
export function shakeDetector() {
  const [across, upDown] = [turnCounter(), turnCounter()];
  let turns: number[] = [];
  return ({ at, x, y }: Sample): boolean => {
    const turnedAcross = across(x);
    const turnedUpDown = upDown(y);
    if (turnedAcross || turnedUpDown) turns.push(at);
    turns = turns.filter((turn) => at - turn <= SHAKE_WITHIN_MS);
    if (turns.length < TURNS_TO_DIZZY) return false;
    turns = [];
    return true;
  };
}

const at = (x: number, y: number) => `translate(${x}px, ${y}px)`;
const gentle = { duration: UI_DURATION_GENTLE_MS, easing: UI_EASE };

/**
 * Once round on the spot, with a small hop. It turns about its middle, not its feet. The frames
 * are set where the spring has got to at each eighth of the time, so that it turns evenly, slow
 * at both ends, on a curve that covers most of its way at once.
 */
function spin(element: HTMLElement) {
  if (!motionAllowed(element)) return;
  const transformOrigin = '50% 56%';
  element.animate(
    [
      { transform: 'translateY(0) rotate(0) scale(1.06, 0.92)', transformOrigin },
      { transform: 'translateY(-6px) rotate(16deg)', transformOrigin, offset: 0.287 },
      { transform: 'translateY(-11px) rotate(56deg)', transformOrigin, offset: 0.627 },
      { transform: 'translateY(-14px) rotate(114deg)', transformOrigin, offset: 0.827 },
      { transform: 'translateY(-15px) rotate(180deg)', transformOrigin, offset: 0.925 },
      { transform: 'translateY(-14px) rotate(246deg)', transformOrigin, offset: 0.969 },
      { transform: 'translateY(-11px) rotate(304deg)', transformOrigin, offset: 0.987 },
      { transform: 'translateY(-6px) rotate(344deg)', transformOrigin, offset: 0.995 },
      { transform: 'translateY(0) rotate(360deg)', transformOrigin },
    ],
    { duration: UI_DURATION_GENTLE_MS, easing: UI_SPRING_SMOOTH },
  );
}

/** Its head goes left and right once, as the spell passes. */
function shakeHead(element: HTMLElement) {
  if (!motionAllowed(element)) return;
  element.animate(
    [
      { transform: 'rotate(0)' },
      { transform: 'rotate(-9deg)', offset: 0.2 },
      { transform: 'rotate(8deg)', offset: 0.45 },
      { transform: 'rotate(-5deg)', offset: 0.7 },
      { transform: 'rotate(0)' },
    ],
    gentle,
  );
}

/** How the figure is pressed and leans at each of `frames`, as a transform. */
function squashes(frames: FlightFrame[]): string[] {
  /** How many frames a squash takes to pass. */
  const passes = 7;
  let [since, side] = [passes, false];
  return frames.map(({ hits, speed }) => {
    if (hits) [since, side] = [0, hits === 'side'];
    const pressed = Math.max(0, 1 - since / passes) * 0.2;
    since += 1;
    const [wide, tall] = side ? [1 - pressed, 1 + pressed * 0.6] : [1 + pressed * 0.6, 1 - pressed];
    const lean = Math.max(-12, Math.min(12, speed * 7));
    return `rotate(${lean.toFixed(2)}deg) scale(${wide.toFixed(3)}, ${tall.toFixed(3)})`;
  });
}

/**
 * Its play, as it is told to the page. It has a word for some (`sources/playLines.ts`), and each
 * is one of its tricks (`found.ts`).
 */
export type NimboPlayed = 'poke' | 'spin' | 'stroke' | 'tickle' | 'fling' | 'dizzy';
/** Sent from its button as each of these happens, with which one in `detail`. */
export const PLAYED = 'nimbo-played';

/** What this needs of `useNimbo`, read at each use: the hook's own parts change with its props. */
export interface NimboHand {
  button: { current: HTMLElement | null };
  figure: { current: HTMLElement | null };
  /**
   * The faces of its play that `NimboArt` does not draw itself, by mood. They are put here when
   * this file has come, which is before it first feels so.
   */
  faces: { current: Partial<Record<NimboMood, NimboExtras>> };
  /** Its count of pokes: picked up, it is out of its rain. */
  pokes: { current: { rainsUntil: number } };
  /** A task is being started. */
  cheers: { current: boolean };
  feel: (mood: NimboMood, ms?: number, after?: () => void) => void;
  /** Glad, or cheering while a task starts: how it is after play. */
  settle: () => void;
  /** Whether it answers play now: not in its rain, a cheer or a dizzy spell. */
  minds: () => boolean;
  onPlay?: (how: 'poke' | 'held') => void;
}

/** What of a pointer's event is read, which may be after the event has passed. */
type Pointer = Pick<
  PointerEvent,
  'type' | 'button' | 'pointerId' | 'pointerType' | 'clientX' | 'clientY'
>;

interface Press {
  id: number;
  x: number;
  y: number;
  held: boolean;
  /** How far it may go from its seat: a drag past the pane's edge would make the page scroll. */
  within: Room;
}

/** The room around its `seat` in the pane that scrolls it, or else in the window. */
function roomAround(element: HTMLElement, seat: DOMRect): Room {
  const pane =
    scrollerOf(element)?.getBoundingClientRect() ??
    new DOMRect(0, 0, window.innerWidth, window.innerHeight);
  return {
    left: pane.left - seat.left,
    right: pane.right - seat.right,
    top: pane.top - seat.top,
    bottom: pane.bottom - seat.bottom,
  };
}

const clamp = (value: number, least: number, most: number) =>
  Math.max(least, Math.min(most, value));

export type NimboPlay = ReturnType<typeof createPlay>;

export function createPlay(hand: () => NimboHand) {
  let press: Press | null = null;
  /** Its way back to its seat, or its flight, which the next press ends. */
  let drift: { cancel: () => void } | null = null;
  /** Set as it is let go, whose click is not a poke. */
  let dropped = false;
  let stroke = { x: 0, way: 0, turns: 0, last: 0 };
  let samples: Sample[] = [];
  let shaken = shakeDetector();
  let dizzy = false;
  let spun = false;
  let tickleTimer: number | undefined;
  let tickling = false;
  /** A tickle came in this press, whose release is no poke. */
  let tickled = false;
  /** A finger or a pen is on it, whose long press would open the system's menu. */
  let finger = false;
  let listensOn: HTMLElement | null = null;
  const noMenu = (event: Event) => {
    if (finger) event.preventDefault();
  };

  for (const mood of ['amazed', 'dizzy'] as const) hand().faces.current[mood] = reactionArt(mood);

  const played = (detail: NimboPlayed) =>
    hand().button.current?.dispatchEvent(new CustomEvent(PLAYED, { bubbles: true, detail }));

  function endTickle() {
    window.clearTimeout(tickleTimer);
    if (!tickling) return;
    tickling = false;
    hand().button.current?.removeAttribute('data-tickled');
  }

  function startTickle() {
    const { button, feel, minds } = hand();
    if (!button.current || !minds()) return;
    tickled = true;
    tickling = true;
    feel('happy');
    played('tickle');
    // It giggles for as long as this is set (`.ui-nimbo[data-tickled]` in globals.css).
    button.current.setAttribute('data-tickled', '');
    tickleTimer = window.setTimeout(() => {
      endTickle();
      hand().settle();
    }, TICKLE_MOST_MS);
  }

  /** It drifts back to its seat like the cloud it is. */
  function driftBack(element: HTMLElement, from: string) {
    if (!motionAllowed(element)) return;
    drift = element.animate([{ transform: from }, { transform: 'none' }], {
      duration: UI_DURATION_GENTLE_MS,
      easing: UI_SPRING_SNAPPY,
    });
  }

  /**
   * Draws its flight frame by frame: a way worked out from its speed has no curve and no length
   * among the motion tokens. Each frame is placed by the time that has passed, so a late one
   * does not slow it.
   */
  function fly(element: HTMLElement, frames: FlightFrame[]) {
    const { figure, feel } = hand();
    const pressed = squashes(frames);
    const last = frames.length - 1;
    let [request, began] = [0, -1];
    const end = () => {
      cancelAnimationFrame(request);
      element.style.transform = '';
      if (figure.current) figure.current.style.transform = '';
      element.removeAttribute('data-flying');
    };
    const draw = (now: number) => {
      if (began < 0) began = now;
      const along = Math.min((now - began) / FRAME_MS, last);
      const [from, to] = [frames[Math.floor(along)]!, frames[Math.ceil(along)]!];
      const part = along - Math.floor(along);
      element.style.transform = at(
        from.x + (to.x - from.x) * part,
        from.y + (to.y - from.y) * part,
      );
      if (figure.current) figure.current.style.transform = pressed[Math.round(along)]!;
      if (along < last) {
        request = requestAnimationFrame(draw);
        return;
      }
      end();
      driftBack(element, at(to.x, to.y));
      hand().settle();
      played('fling');
    };
    // Over the page while it flies, as in the hand.
    element.setAttribute('data-flying', '');
    element.style.transform = at(frames[0]!.x, frames[0]!.y);
    request = requestAnimationFrame(draw);
    // Caught, it stays where it is: the press reads its place before it ends the flight.
    drift = { cancel: end };
    feel('amazed');
  }

  function down(event: Pointer) {
    const element = hand().button.current;
    // A second finger does not take it from the first.
    if (!element || event.button !== 0 || press) return;
    dropped = false;
    if (element !== listensOn) {
      listensOn?.removeEventListener('contextmenu', noMenu);
      element.addEventListener('contextmenu', noMenu);
      listensOn = element;
    }
    // Caught on its way back or in flight, it stays where it was caught. The movement goes
    // first: it would hide the drag.
    const caught = element.getBoundingClientRect();
    drift?.cancel();
    drift = null;
    const seat = element.getBoundingClientRect();
    const [x, y] = [caught.left - seat.left, caught.top - seat.top];
    press = {
      id: event.pointerId,
      x: event.clientX - x,
      y: event.clientY - y,
      held: Math.hypot(x, y) >= 1,
      within: roomAround(element, seat),
    };
    finger = event.pointerType !== 'mouse';
    samples = [];
    shaken = shakeDetector();
    dizzy = false;
    tickled = false;
    endTickle();
    if (press.held) {
      element.style.transform = at(x, y);
      hand().feel('held');
    } else {
      tickleTimer = window.setTimeout(startTickle, TICKLE_AFTER_MS);
    }
  }

  function stroked(x: number, now: number) {
    const way = Math.sign(x - stroke.x);
    if (!way) return;
    const turned = stroke.way !== 0 && way !== stroke.way;
    const turns = now - stroke.last > STROKE_GAP_MS ? 0 : stroke.turns + (turned ? 1 : 0);
    stroke = { x, way, turns, last: now };
    if (turns < TURNS_TO_STROKE) return;
    stroke.turns = 0;
    if (!hand().minds()) return;
    hand().feel('happy', GLAD_MS);
    played('stroke');
  }

  function move(event: Pointer, now: number) {
    const element = hand().button.current;
    if (!element || !press || press.id !== event.pointerId) {
      if (!press) stroked(event.clientX, now);
      return;
    }
    const [x, y] = [event.clientX - press.x, event.clientY - press.y];
    if (!press.held && Math.hypot(x, y) < PICKED_UP_PX) return;
    if (!press.held) {
      press.held = true;
      hand().onPlay?.('held');
      hand().pokes.current.rainsUntil = 0;
      hand().feel('held');
    }
    endTickle();
    const { left, right, top, bottom } = press.within;
    const sample = { at: now, x: clamp(x, left, right), y: clamp(y, top, bottom) };
    element.style.transform = at(sample.x, sample.y);
    samples = [...samples.filter((earlier) => sample.at - earlier.at <= 200), sample];
    if (dizzy || !shaken(sample)) return;
    dizzy = true;
    hand().feel('dizzy');
  }

  /**
   * Whether this saw to how it feels as it is let go, and to its way back: dizzy it sways on its
   * seat, thrown it flies first.
   */
  function fliesOrSways(element: HTMLElement, room: Room, now: number): boolean {
    const last = samples[samples.length - 1];
    if (!last) return false;
    if (dizzy) {
      hand().feel('dizzy', DIZZY_MS, () => {
        const figure = hand().figure.current;
        if (figure) shakeHead(figure);
        played('dizzy');
      });
      driftBack(element, at(last.x, last.y));
      return true;
    }
    const velocity = motionAllowed(element) ? flingVelocity(samples, now) : null;
    if (!velocity) return false;
    const inside = (least: number, most: number) =>
      most - least > 2 * CLEAR_PX ? [least + CLEAR_PX, most - CLEAR_PX] : [least, most];
    const [left, right] = inside(room.left, room.right);
    const [top, bottom] = inside(room.top, room.bottom);
    fly(element, flightPath(last, velocity, { left, right, top, bottom }));
    return true;
  }

  function letGo(event: Pointer, now: number) {
    const [element, was] = [hand().button.current, press];
    if (!element || !was || was.id !== event.pointerId) return;
    press = null;
    finger = false;
    window.clearTimeout(tickleTimer);
    // The release may end in a click, which is not a poke.
    const drops = event.type === 'pointerup';
    if (!was.held) {
      if (tickling) {
        endTickle();
        hand().settle();
      }
      if (tickled) dropped = drops;
      return;
    }
    const from = element.style.transform;
    element.style.transform = '';
    dropped = drops;
    // A cheer that began in the hand shows now. Else shaken it stays dizzy, and thrown it flies.
    if (!hand().cheers.current && fliesOrSways(element, was.within, now)) return;
    hand().settle();
    driftBack(element, from);
  }

  return {
    /** Any event of the pointer on its button, which happened at `now`. */
    pointer(event: Pointer, now: number) {
      if (event.type === 'pointerdown') down(event);
      else if (event.type === 'pointermove') move(event, now);
      else letGo(event, now);
    },

    /** Whether it is in the reader's hand. */
    held: () => press?.held === true,

    /** Whether the click that came, `byPointer` or by a key, ends a drag or a tickle. */
    dropped(byPointer: boolean): boolean {
      const afterDrop = dropped && byPointer;
      dropped = false;
      return afterDrop;
    },

    /**
     * Answers the poke that is number `index` of a row, `gap` after the one before. The second of
     * two fast pokes is a spin; the row goes on counting.
     */
    poked(index: number, gap: number) {
      const figure = hand().figure.current;
      if (!figure) return;
      spun = !spun && gap < DOUBLE_POKE_MS;
      if (spun) spin(figure);
      else playTrick(figure, index);
      played(spun ? 'spin' : 'poke');
    },

    trick(index: number) {
      const figure = hand().figure.current;
      if (figure) playTrick(figure, index);
    },

    /** The page leaves. */
    end() {
      endTickle();
      drift?.cancel();
      listensOn?.removeEventListener('contextmenu', noMenu);
    },
  };
}

playCame(createPlay);
