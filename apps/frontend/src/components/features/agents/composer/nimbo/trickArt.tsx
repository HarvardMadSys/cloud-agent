import type { ReactNode } from 'react';
import type { Trick } from './found';
import { NimboArt, type NimboMood } from './NimboArt';
import type { NimboWeather } from './NimboWeather';
import { reactionArt } from './reactionArt';

/*
 * Nimbo as it looks in each of its tricks, for the list of them (`settings/NimboTricks.tsx`): the
 * face and what it wears are those of the trick itself, and a trick that has neither of its own
 * has a small sign beside it. Drawn in the units of its picture, like `props/`.
 */

const INK = 'currentColor';
const CRIMSON = '#A51C30';
const GOLD = { fill: '#F2C063', stroke: '#C9922E' };
const round = { strokeLinecap: 'round', strokeLinejoin: 'round' } as const;

/** The pointer that pokes it. */
const Pointer = () => (
  <path
    transform="translate(96 44) scale(1.5)"
    d="M0 0v17l4.6 -4.2l3.2 7.4l3 -1.3l-3.2 -7.3h6.2z"
    fill="#FFF"
    stroke={INK}
    strokeWidth="1.5"
    {...round}
  />
);

/** Round it goes. */
const Turn = () => (
  <g fill="none" stroke={INK} strokeWidth="3" {...round}>
    <path d="M9 66q-8 -18 4 -36M6 32l7 -2l2 8" />
    <path d="M111 26q8 18 -4 36M114 60l-7 2l-2 -8" />
  </g>
);

const Heart = () => (
  <path
    transform="translate(91 10)"
    d="M9 5C7 -1 0 0 0 6C0 11 6 14 9 17C12 14 18 11 18 6C18 0 11 -1 9 5Z"
    fill="#E8747C"
    stroke={CRIMSON}
    strokeWidth="1.8"
    {...round}
  />
);

/** The air it leaves behind as it flies. */
const Speed = () => (
  <path d="M-2 44h15M-8 58h19M-2 72h15" fill="none" stroke={INK} strokeWidth="3" {...round} />
);

/** The feather that tickles it. */
const Feather = () => (
  <g transform="translate(98 66) rotate(-38)" {...round}>
    <path d="M0 0q5 -9 16 -9q9 0 12 5q-5 8 -15 8q-7 0 -13 -4z" {...GOLD} strokeWidth="1.8" />
    <path d="M-5 2l5 -2h19" fill="none" stroke={GOLD.stroke} strokeWidth="1.8" />
  </g>
);

/** A page of many lines. */
const Page = () => (
  <g {...round}>
    <rect x="101" y="28" width="23" height="44" rx="2.5" fill="#FFF" stroke={INK} strokeWidth="2" />
    <path
      d="M106 37h13M106 44h13M106 51h13M106 58h13M106 65h8"
      stroke={INK}
      strokeWidth="1.8"
      opacity=".55"
    />
  </g>
);

/** Words that rain on it. */
const Words = () => (
  <path
    d="M10 8h11M27 -3h15M82 -2h13M100 9h11M4 24h9M106 25h10"
    fill="none"
    stroke="#5F8FD0"
    strokeWidth="3.2"
    {...round}
  />
);

/** A tag with its name on it. */
const NameTag = () => (
  <g transform="rotate(9 106 20)" {...round}>
    <rect x="90" y="8" width="32" height="23" rx="3.5" fill="#FFF" stroke={INK} strokeWidth="2" />
    <path d="M90 16v-4.5a3.5 3.5 0 0 1 3.5 -3.5h25a3.5 3.5 0 0 1 3.5 3.5v4.5z" fill={CRIMSON} />
    <path d="M96 24h20" stroke={INK} strokeWidth="2.6" />
  </g>
);

/** The file it caught. */
const Sheet = () => (
  <g transform="rotate(-13 14 72)" {...round}>
    <path d="M3 56h15l7 7v25h-22z" fill="#FFF" stroke={INK} strokeWidth="2" />
    <path d="M18 56v7h7" fill="none" stroke={INK} strokeWidth="2" />
    <path d="M8 71h12M8 78h12" stroke={INK} strokeWidth="1.8" opacity=".55" />
  </g>
);

/** A clear sky. */
const Sun = () => (
  <g {...round}>
    <path
      d="M102 2v4M102 30v4M86 18h4M114 18h4M90.7 6.7l2.8 2.8M110.5 26.5l2.8 2.8M90.7 29.3l2.8 -2.8M110.5 9.5l2.8 -2.8"
      stroke={GOLD.stroke}
      strokeWidth="2.4"
    />
    <circle cx="102" cy="18" r="7.5" {...GOLD} strokeWidth="1.8" />
  </g>
);

/** The light and the dark theme. */
const DayAndNight = () => (
  <g>
    <path d="M102 8a10 10 0 0 0 0 20z" fill={GOLD.fill} />
    <path d="M102 8a10 10 0 0 1 0 20z" fill="#2B3450" />
    <circle cx="102" cy="18" r="10" fill="none" stroke={INK} strokeWidth="2" />
  </g>
);

const SNOW: NimboWeather = {
  sky: 'snow',
  heavy: false,
  isDay: true,
  temperatureC: -2,
  windKmh: 4,
};

interface TrickLook {
  mood?: NimboMood;
  wears?: string;
  weather?: NimboWeather;
  /** Beside it. Null where what it wears is the sign. */
  sign?: ReactNode;
}

const LOOKS: Record<Trick, TrickLook> = {
  poke: { mood: 'happy', sign: <Pointer /> },
  spin: { mood: 'happy', sign: <Turn /> },
  rain: { mood: 'stormy' },
  stroke: { mood: 'happy', sign: <Heart /> },
  pickup: { mood: 'held' },
  fling: { mood: 'amazed', sign: <Speed /> },
  dizzy: { mood: 'dizzy' },
  tickle: { mood: 'happy', sign: <Feather /> },
  asleep: { mood: 'asleep' },
  long: { mood: 'amazed', sign: <Page /> },
  paste: { mood: 'amazed', sign: <Words /> },
  name: { mood: 'happy', sign: <NameTag /> },
  polite: { mood: 'happy', wears: 'flower', sign: null },
  file: { mood: 'happy', sign: <Sheet /> },
  cleared: { sign: <Sun /> },
  reading: { wears: 'book' },
  theme: { wears: 'blink', sign: <DayAndNight /> },
  juggling: { wears: 'juggling3' },
  nightcap: { wears: 'nightcap' },
  partyHat: { wears: 'partyHat' },
  back: { mood: 'cheering' },
  milestone: { mood: 'rainbow' },
  weather: { weather: SNOW },
};

/**
 * Nimbo in `trick`, as a picture. It is still until the pointer is over its tile
 * (`.ui-nimbo-tile` in globals.css).
 */
export function TrickPicture({ trick }: { trick: Trick }) {
  const { mood = 'calm', wears, weather, sign } = LOOKS[trick];
  const art = reactionArt(mood, wears);
  const signed = sign !== undefined;
  return (
    <span
      aria-hidden="true"
      className="ui-nimbo ui-nimbo-tile"
      data-mood={mood}
      data-sky={weather?.sky}
      // With a sign beside it, the sparks of its gladness would be one thing too many.
      data-signed={signed ? '' : undefined}
    >
      <NimboArt mood={mood} weather={weather} extras={signed ? { ...art, marks: sign } : art} />
    </span>
  );
}

/** The outline of a trick that has not been found: no face, and nothing that tells which it is. */
export function TrickUnfound() {
  return (
    <span aria-hidden="true" className="ui-nimbo ui-nimbo-tile" data-unfound="">
      <svg viewBox="0 0 120 104" className="h-full w-full overflow-visible" {...round}>
        <g fill="none" stroke={INK} strokeWidth="3" strokeDasharray="5 7">
          {/* Its feet, its curl and its body, as `NimboArt` draws them. */}
          <path d="M48.5 90v6M71.5 90v6" strokeWidth="9" strokeDasharray="none" opacity=".45" />
          <path d="M62 25q-3 -11 6 -13q8 -1 7 6q-2 5 -7 2" strokeDasharray="none" opacity=".7" />
          <path
            className="ui-nimbo-ghost"
            d="M30 88C15 88 8 78 11 67C13 59 19 55 25 55C23 40 34 30 46 32C52 22 71 21 78 32C91 30 100 41 97 55C105 56 111 63 110 72C109 82 102 88 91 88Z"
          />
        </g>
        {/* The question mark of `ReactionFaces.tsx`, larger and in the middle of its body. */}
        <g fill="none" stroke={INK}>
          <path
            d="M51.2 54.1q0 -8.8 8.8 -8.8q8.8 0 8.8 7.5q0 5 -5 7.5q-3.8 2.5 -3.8 6.3"
            strokeWidth="4.2"
          />
          <path d="M60 76.6v.1" strokeWidth="5" />
        </g>
      </svg>
    </span>
  );
}
