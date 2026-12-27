import type { NimboMood, ReactionMood } from './NimboArt';

// The faces Nimbo makes at what happens around it, and the marks beside them. Not part of the
// first load: they come with its reactions (`reactionArt.tsx`).

const DARK = '#2B3450';
const INK = 'currentColor';

const LINE = {
  fill: 'none',
  stroke: DARK,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
} as const;

/**
 * An eye under a lowered lid: an ellipse cut straight across, `lid` above its middle. The cut
 * leans by `lean` towards the nose: down for a set look, up for a sad one.
 */
function LiddedEye({ x, y, lid, lean }: { x: number; y: number; lid: number; lean: number }) {
  const [rx, ry] = [4.4, 5.4];
  const side = x < 60 ? 1 : -1;
  /** Where the lid meets the rim, on the side of the nose and away from it. */
  const meets = (height: number) => rx * Math.sqrt(1 - (height / ry) ** 2);
  const [inner, outer] = [lid - lean, lid + lean];
  const from = `${x - side * meets(outer)} ${y - outer}`;
  const to = `${x + side * meets(inner)} ${y - inner}`;
  return (
    <path
      d={`M${from}L${to}A${rx} ${ry} 0 ${side > 0 ? '1 1' : '1 0'} ${from}Z`}
      fill={DARK}
      stroke={DARK}
      strokeWidth="1.4"
      strokeLinejoin="round"
    />
  );
}

/** One eye larger than the other, and a mouth that cannot settle. */
function Confused() {
  return (
    <>
      <g className="ui-nimbo-eyes">
        <ellipse cx="48" cy="55.5" rx="3.8" ry="5" fill={DARK} />
        <circle cx="49.4" cy="53.4" r="1.4" fill="#FFF" />
        <ellipse cx="72" cy="54" rx="5.4" ry="7" fill={DARK} />
        <circle cx="74" cy="51" r="2" fill="#FFF" />
      </g>
      <path d="M64.5 43.5q7 -4 13 -0.5" {...LINE} strokeWidth="2.2" />
      <path d="M53 64.5q2.4 -3 4.7 0t4.7 0t4.6 0" {...LINE} strokeWidth="2.2" />
    </>
  );
}

/** Round eyes that take it all in, and a small open mouth. */
function Amazed() {
  return (
    <>
      <g className="ui-nimbo-eyes">
        {[47.5, 72.5].map((x) => (
          <g key={x}>
            <circle cx={x} cy="54" r="6.6" fill={DARK} />
            <circle cx={x + 2} cy="51.2" r="2.5" fill="#FFF" />
            <circle cx={x - 2.4} cy="56.6" r="1.1" fill="#FFF" />
          </g>
        ))}
      </g>
      <ellipse cx="60" cy="66" rx="3" ry="3.6" fill="#7A2F3B" stroke={DARK} strokeWidth="2.2" />
    </>
  );
}

/** Set eyes and a small smile: it has work to do and does not mind. */
function Busy() {
  return (
    <>
      <g className="ui-nimbo-eyes">
        {[48, 72].map((x) => (
          <g key={x}>
            <LiddedEye x={x} y={55.6} lid={2.8} lean={0.35} />
            <circle cx={x + 1.4} cy="55" r="1.5" fill="#FFF" />
          </g>
        ))}
      </g>
      <path d="M55 63q5 4 10 0" {...LINE} strokeWidth="2.2" />
    </>
  );
}

/** Eyes cast down under short brows, and a small downward mouth. */
function Sad() {
  return (
    <>
      {[48, 72].map((x) => (
        <g key={x}>
          <LiddedEye x={x} y={57} lid={1.6} lean={-1.1} />
          <circle cx={x - 0.6} cy="59.4" r="1.4" fill="#FFF" />
        </g>
      ))}
      <path d="M42.5 48.6l8 -3M77.5 48.6l-8 -3" {...LINE} strokeWidth="2.4" />
      <path d="M55.5 67q4.5 -4 9 0" {...LINE} strokeWidth="2.2" />
    </>
  );
}

/** A coil from the middle of an eye outwards, `turns` times round. */
function coil(x: number, y: number, turns: number, radius: number): string {
  const steps = 28;
  return Array.from({ length: steps + 1 }, (_, step) => {
    const along = step / steps;
    const angle = along * turns * 2 * Math.PI;
    const [px, py] = [x + radius * along * Math.cos(angle), y + radius * along * Math.sin(angle)];
    return `${step ? 'L' : 'M'}${px.toFixed(1)} ${py.toFixed(1)}`;
  }).join('');
}

/** Eyes that go round and round, and a mouth that wavers: it was shaken. */
function Dizzy() {
  return (
    <>
      {[47.5, 72.5].map((x) => (
        <g key={x} className="ui-nimbo-coil">
          {/* The ring holds the coil's middle still as it turns. */}
          <circle cx={x} cy="54.5" r="6.6" fill="#FFF" stroke={DARK} strokeWidth="1.6" />
          <path d={coil(x, 54.5, 1.6, 5)} {...LINE} strokeWidth="2" />
        </g>
      ))}
      <path d="M52 66q2.7 -3.4 5.3 0t5.4 0t5.3 0" {...LINE} strokeWidth="2.2" />
    </>
  );
}

/** Whether `mood` is one of those drawn here. */
export const reacts = (mood: NimboMood): mood is ReactionMood => mood in FACES;

const FACES: Record<ReactionMood, () => JSX.Element> = {
  confused: Confused,
  amazed: Amazed,
  busy: Busy,
  sad: Sad,
  dizzy: Dizzy,
};

/** Its eyes, brows and mouth, in place of the face of `NimboArt`. */
export function ReactionFace({ mood }: { mood: ReactionMood }) {
  const Drawn = FACES[mood];
  return <Drawn />;
}

function Question() {
  return (
    <g className="ui-nimbo-question" fill="none" stroke={INK} strokeLinecap="round">
      <path d="M91 13q0 -7 7 -7q7 0 7 6q0 4 -4 6q-3 2 -3 5" strokeWidth="3.4" />
      <path d="M98 31v.1" strokeWidth="4" />
    </g>
  );
}

function Effort() {
  return (
    <>
      <path
        className="ui-nimbo-sweat"
        d="M89 29q6.4 8.6 0 12q-6.4 -3.4 0 -12z"
        fill="#5F8FD0"
        stroke={INK}
        strokeWidth="2"
        strokeLinejoin="round"
      />
      <g
        className="ui-nimbo-ticks"
        fill="none"
        stroke={INK}
        strokeWidth="2.6"
        strokeLinecap="round"
      >
        <path d="M6 50l-6 -3M4 60h-7M6 70l-6 3" />
        <path d="M114 50l6 -3M116 60h7M114 70l6 3" />
      </g>
    </>
  );
}

const STAR = 'l2 4.5 4.5 2 -4.5 2 -2 4.5 -2 -4.5 -4.5 -2 4.5 -2z';

/** Two small stars that go round its head under the curl, half a turn apart (`ui-nimbo-orbit`). */
function Stars() {
  return (
    <g fill="#E9B44C" stroke="#B9862A" strokeWidth="0.8" strokeLinejoin="round">
      <path className="ui-nimbo-orbit" d={`M63 13.5${STAR}`} />
      <path className="ui-nimbo-orbit" d={`M63 13.5${STAR}`} />
    </g>
  );
}

/** What stands beside it, outside its body: a question, the signs of work, or stars. */
export function ReactionMarks({ mood }: { mood: ReactionMood }) {
  if (mood === 'confused') return <Question />;
  if (mood === 'busy') return <Effort />;
  if (mood === 'dizzy') return <Stars />;
  return null;
}
