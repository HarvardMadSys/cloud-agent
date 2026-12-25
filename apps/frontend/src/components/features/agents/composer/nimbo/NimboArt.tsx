import dynamic from 'next/dynamic';
import { bearing, type NimboWeather } from './NimboWeather';

// Only for a reader who has the weather on, so it is no part of the first load.
const drawing = () => import('./WeatherDrawing');
const WeatherBehind = dynamic(() => drawing().then((parts) => parts.WeatherBehind));
const Footwear = dynamic(() => drawing().then((parts) => parts.Footwear));
const Headwear = dynamic(() => drawing().then((parts) => parts.Headwear));
const WeatherInFront = dynamic(() => drawing().then((parts) => parts.WeatherInFront));

/** How Nimbo feels: its face and its weather follow from this (`.ui-nimbo` in globals.css). */
export type NimboMood = 'calm' | 'happy' | 'cheering' | 'held' | 'asleep' | 'stormy' | 'rainbow';

/** Its outline, which is lighter in the dark theme. */
const INK = 'currentColor';
const CRIMSON = '#A51C30';

/** Eyes that are closed in a curve: up when it is glad, down when it sleeps. */
function ClosedEyes({ up }: { up: boolean }) {
  const bend = up ? -5 : 5;
  return (
    <path
      d={`M43 56q5 ${bend} 10 0M67 56q5 ${bend} 10 0`}
      fill="none"
      stroke="#2B3450"
      strokeWidth="2.6"
      strokeLinecap="round"
    />
  );
}

function OpenEyes({ wide }: { wide: boolean }) {
  const height = wide ? 7 : 5.6;
  return (
    <g className="ui-nimbo-eyes">
      {[48, 72].map((x) => (
        <g key={x}>
          <ellipse cx={x} cy="55" rx={wide ? 4.8 : 4.2} ry={height} fill="#2B3450" />
          <circle cx={x + 1.5} cy="52.6" r="1.6" fill="#FFF" />
        </g>
      ))}
    </g>
  );
}

const MOUTHS: Record<NimboMood, string> = {
  calm: 'M56 63q4 4 8 0',
  happy: 'M54 62q6 7 12 0',
  cheering: 'M53 61q7 12 14 0z',
  held: 'M57 65a3 3.4 0 1 0 6 0a3 3.4 0 1 0 -6 0',
  asleep: 'M57 64q3 2 6 0',
  stormy: 'M55 66q5 -5 10 0',
  rainbow: 'M53 61q7 12 14 0z',
};

function Rainbow() {
  return (
    <g className="ui-nimbo-rainbow" fill="none" strokeWidth="4" strokeLinecap="round">
      <path d="M12 44a48 48 0 0 1 96 0" stroke="#E8747C" />
      <path d="M17 44a43 43 0 0 1 86 0" stroke="#F2C063" />
      <path d="M22 44a38 38 0 0 1 76 0" stroke="#7DBE9B" />
      <path d="M27 44a33 33 0 0 1 66 0" stroke="#7FA6DE" />
    </g>
  );
}

function Downpour() {
  return (
    <g className="ui-nimbo-rain" stroke="#5F8FD0" strokeWidth="3" strokeLinecap="round">
      {[24, 38, 60, 82, 98].map((x) => (
        <path key={x} d={`M${x} 92l-2 7`} />
      ))}
    </g>
  );
}

function Snore() {
  return (
    <g
      className="ui-nimbo-snore"
      fill="none"
      stroke={INK}
      strokeWidth="2.6"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M94 28h8l-8 9h8" />
      <path d="M106 12h6l-6 7h6" />
    </g>
  );
}

function Sparks() {
  return (
    <g className="ui-nimbo-sparks" fill="#E9B44C">
      <path d="M14 34l2.4 5.6 5.6 2.4 -5.6 2.4 -2.4 5.6 -2.4 -5.6 -5.6 -2.4 5.6 -2.4z" />
      <path d="M106 28l2 4.6 4.6 2 -4.6 2 -2 4.6 -2 -4.6 -4.6 -2 4.6 -2z" />
      <path d="M36 12l1.6 3.8 3.8 1.6 -3.8 1.6 -1.6 3.8 -1.6 -3.8 -3.8 -1.6 3.8 -1.6z" />
    </g>
  );
}

function Face({ mood }: { mood: NimboMood }) {
  const glad = mood === 'happy' || mood === 'cheering' || mood === 'rainbow';
  const openMouth = mood === 'cheering' || mood === 'rainbow' || mood === 'held';
  return (
    <>
      {glad || mood === 'asleep' ? <ClosedEyes up={glad} /> : <OpenEyes wide={mood === 'held'} />}
      <path
        d={MOUTHS[mood]}
        fill={openMouth ? '#7A2F3B' : 'none'}
        stroke="#2B3450"
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </>
  );
}

/** Nimbo, Cloud Agent's mascot: a small cloud with a curl, a crimson scarf and dangling feet. */
export function NimboArt({ mood = 'calm', weather }: { mood?: NimboMood; weather?: NimboWeather }) {
  return (
    <svg viewBox="0 0 120 104" className="h-full w-full overflow-visible" aria-hidden="true">
      {weather ? <WeatherBehind weather={weather} /> : null}
      {mood === 'rainbow' ? <Rainbow /> : null}
      <g className="ui-nimbo-feet" fill={INK}>
        {[44, 67].map((x) => (
          <g key={x} transform={`translate(${x} 0)`}>
            <g className="ui-nimbo-foot">
              <rect y="82" width="9" height="17" rx="4.5" />
              {weather ? <Footwear weather={weather} /> : null}
            </g>
          </g>
        ))}
      </g>
      <g className="ui-nimbo-body" {...(weather && bearing(weather))}>
        <path
          d="M62 25q-3 -11 6 -13q8 -1 7 6q-2 5 -7 2"
          fill="none"
          stroke={INK}
          strokeWidth="3"
          strokeLinecap="round"
        />
        <path
          className="ui-nimbo-puff"
          d="M30 88C15 88 8 78 11 67C13 59 19 55 25 55C23 40 34 30 46 32C52 22 71 21 78 32C91 30 100 41 97 55C105 56 111 63 110 72C109 82 102 88 91 88Z"
          stroke={INK}
          strokeWidth="3"
          strokeLinejoin="round"
        />
        <path
          d="M34 47q3 -8 11 -8"
          fill="none"
          stroke="#FFF"
          strokeWidth="4"
          strokeLinecap="round"
          opacity=".9"
        />
        <g fill="#F0A3AC" className="ui-nimbo-cheeks">
          <ellipse cx="38" cy="63" rx="5" ry="3.2" />
          <ellipse cx="82" cy="63" rx="5" ry="3.2" />
        </g>
        <Face mood={mood} />
        {weather ? <Headwear weather={weather} /> : null}
        <g fill={CRIMSON} stroke="#74101F" strokeWidth="2" strokeLinejoin="round">
          <path className="ui-nimbo-scarf" d="M84 78L101 82L98 97L90 94L83 97Z" />
          <path d="M26 72Q60 86 95 71L97 79Q60 95 24 80Z" />
        </g>
      </g>
      {mood === 'stormy' ? <Downpour /> : null}
      {weather ? <WeatherInFront weather={weather} /> : null}
      {mood === 'asleep' ? <Snore /> : null}
      {mood === 'cheering' || mood === 'happy' ? <Sparks /> : null}
    </svg>
  );
}
