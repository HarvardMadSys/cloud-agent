import { isFreezing, isWindy, type NimboWeather } from './NimboWeather';

const isFair = ({ sky }: NimboWeather) => sky === 'clear' || sky === 'partly_cloudy';
const wearsShades = (weather: NimboWeather) =>
  weather.isDay && isFair(weather) && weather.temperatureC >= 27;
const wearsBoots = ({ sky }: NimboWeather) => sky === 'rain' || sky === 'thunder';
/** Snow on its head says so already. */
const wearsIcicles = (weather: NimboWeather) => weather.sky !== 'snow' && isFreezing(weather);

const SMALL_CLOUD = 'M4 18C-1 18 -1 10 5 10C5 3 15 1 18 7C25 5 28 11 25 14C27 17 24 18 22 18Z';

function SmallCloud({ x, y }: { x: number; y: number }) {
  return (
    <g transform={`translate(${x} ${y})`}>
      <path
        className="ui-nimbo-friend"
        d={SMALL_CLOUD}
        stroke="currentColor"
        strokeWidth="2"
        strokeLinejoin="round"
      />
    </g>
  );
}

function Sun() {
  return (
    <g transform="translate(25 31)">
      <path
        className="ui-nimbo-rays"
        d="M0 17.5L0 22.5M12.4 12.4L15.9 15.9M17.5 0L22.5 0M12.4 -12.4L15.9 -15.9M0 -17.5L0 -22.5M-12.4 -12.4L-15.9 -15.9M-17.5 0L-22.5 0M-12.4 12.4L-15.9 15.9"
        stroke="#EDB04A"
        strokeWidth="3.2"
        strokeLinecap="round"
      />
      <circle r="13" fill="#F8CD63" stroke="#DE9A33" strokeWidth="2" />
    </g>
  );
}

function Night() {
  return (
    <g>
      <path
        d="M29 13A16 16 0 1 0 41 34A13 13 0 0 1 29 13Z"
        fill="#F6DE9A"
        stroke="#CFA04B"
        strokeWidth="2"
        strokeLinejoin="round"
      />
      <g className="ui-nimbo-stars" fill="#E3B24F">
        <path d="M7 6l1.6 3.8 3.8 1.6 -3.8 1.6 -1.6 3.8 -1.6 -3.8 -3.8 -1.6 3.8 -1.6z" />
        <path d="M48 4l1.4 3.2 3.2 1.4 -3.2 1.4 -1.4 3.2 -1.4 -3.2 -3.2 -1.4 3.2 -1.4z" />
        <path d="M106 30l1.8 4.2 4.2 1.8 -4.2 1.8 -1.8 4.2 -1.8 -4.2 -4.2 -1.8 4.2 -1.8z" />
      </g>
    </g>
  );
}

function Wind() {
  return (
    <g className="ui-nimbo-wind" fill="none" strokeLinecap="round">
      <g stroke="#8FA6CF" strokeWidth="2.6">
        <path d="M-6 38h22q7 0 7 -6q0 -5 -5 -5" />
        <path d="M-10 62h16" />
        <path d="M96 24h16q7 0 7 6q0 5 -5 5" />
      </g>
      <path className="ui-nimbo-leaf" d="M0 80q6 -9 14 -4q-5 9 -14 4z" fill="#D98B4A" />
    </g>
  );
}

/** What is in the sky behind Nimbo. */
export function WeatherBehind({ weather }: { weather: NimboWeather }) {
  const { sky, isDay } = weather;
  return (
    <>
      {isFair(weather) ? isDay ? <Sun /> : <Night /> : null}
      {sky === 'partly_cloudy' ? <SmallCloud x={86} y={20} /> : null}
      {sky === 'fog' ? (
        <g className="ui-nimbo-fog" fill="none" strokeLinecap="round" strokeWidth="8">
          <path d="M-6 44h44M92 34h20" />
        </g>
      ) : null}
      {sky === 'cloudy' ? (
        <>
          <SmallCloud x={6} y={26} />
          <SmallCloud x={88} y={20} />
        </>
      ) : null}
      {isWindy(weather) ? <Wind /> : null}
    </>
  );
}

function Boot() {
  return (
    <path
      d="M-1.5 87h12v7q7 0 7 5.5q0 2 -2 2h-15q-2 0 -2 -2z"
      fill="#F2BE4E"
      stroke="#B97F26"
      strokeWidth="1.8"
      strokeLinejoin="round"
    />
  );
}

/** On the foot whose left edge is at 0. */
export function Footwear({ weather }: { weather: NimboWeather }) {
  return wearsBoots(weather) ? <Boot /> : null;
}

/** What Nimbo has on its head and over its eyes. */
export function Headwear({ weather }: { weather: NimboWeather }) {
  return (
    <>
      {weather.sky === 'snow' ? (
        <path
          className="ui-nimbo-snowcap"
          d="M29 42C32 33 39 31 46 32C52 22 71 21 78 32C87 31 94 36 96 43Q91 48 86 42Q80 48 73 40Q66 46 59 39Q52 47 45 41Q37 49 29 42Z"
          fill="#FFF"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinejoin="round"
        />
      ) : null}
      {wearsIcicles(weather) ? (
        <path
          d="M17 86l3.5 13l3.5 -11.5l3 6.5l3 -6.5zM86 87.5l3 7l3 -7l4 11.5l4 -14z"
          fill="#D9F0FB"
          stroke="#7FA9CC"
          strokeWidth="1.6"
          strokeLinejoin="round"
        />
      ) : null}
      {wearsShades(weather) ? (
        <g className="ui-nimbo-shades" strokeLinejoin="round" strokeLinecap="round">
          <path d="M32 50L40 49h40l8 1" fill="none" stroke="#1F2536" strokeWidth="2.6" />
          <path d="M39 49h18v5q0 8 -8 8h-2q-8 0 -8 -8z" fill="#1F2536" />
          <path d="M63 49h18v5q0 8 -8 8h-2q-8 0 -8 -8z" fill="#1F2536" />
          <path d="M44 52l-2 5M68 52l-2 5" stroke="#FFF" strokeWidth="2" opacity=".75" />
        </g>
      ) : null}
    </>
  );
}

const DROPS = [24, 60, 98, 38, 82, 14, 50, 90];
const FLAKES = [4, 60, 108, 30, 88, 14, 46, 100, 74, 22, 115];

function dropsOf({ sky, heavy }: NimboWeather) {
  if (sky === 'drizzle') return 4;
  if (sky === 'rain' || sky === 'thunder') return heavy ? 8 : 5;
  return 0;
}

/** What falls or drifts in front of Nimbo. */
export function WeatherInFront({ weather }: { weather: NimboWeather }) {
  const { sky, heavy } = weather;
  const drops = DROPS.slice(0, dropsOf(weather));
  return (
    <>
      {drops.length > 0 ? (
        <g
          className="ui-nimbo-rain"
          data-pace={sky === 'drizzle' ? 'slow' : heavy ? 'fast' : undefined}
          stroke="#5F8FD0"
          strokeWidth={sky === 'drizzle' ? 2.6 : 3}
          strokeLinecap="round"
        >
          {drops.map((x) => (
            <path key={x} d={sky === 'drizzle' ? `M${x} 92l-1 3.5` : `M${x} 92l-2 7`} />
          ))}
        </g>
      ) : null}
      {sky === 'thunder' ? (
        <path
          className="ui-nimbo-bolt"
          d="M27 84L16 98h8l-5 13l16 -17h-8l6 -10z"
          fill="#F8CD63"
          stroke="#C98A2B"
          strokeWidth="1.8"
          strokeLinejoin="round"
        />
      ) : null}
      {sky === 'snow' ? (
        <g className="ui-nimbo-snow" fill="#FFF" stroke="#8FA9D6" strokeWidth="1.4">
          {FLAKES.slice(0, heavy ? 11 : 7).map((x, index) => (
            <circle key={x} cx={x} cy={10 + ((index * 37) % 80)} r={index % 2 ? 2.4 : 3.2} />
          ))}
        </g>
      ) : null}
      {sky === 'fog' ? (
        <g className="ui-nimbo-fog" fill="none" strokeLinecap="round" strokeWidth="8">
          <path d="M-4 80h40M52 80h16" />
          <path d="M50 91h62" />
          <path d="M2 102h66M84 102h12" />
        </g>
      ) : null}
    </>
  );
}
