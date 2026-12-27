const BALLS = [
  { fill: '#A51C30', stroke: '#74101F' },
  { fill: '#F2C063', stroke: '#C9922E' },
  { fill: '#7FA6DE', stroke: '#4F78B4' },
];
/** How far apart they rest. */
const APART = 15;

/**
 * The balls it juggles, one for each running task. Each is drawn where it rests, in a row over
 * its head, which is where reduced motion leaves it: the movement is the stylesheet's
 * (`.ui-nimbo-ball`), and replaces the `transform` that sets a ball in its place in the row.
 */
function Balls({ count }: { count: number }) {
  return (
    <g className="ui-nimbo-balls" data-count={count}>
      {BALLS.slice(0, count).map(({ fill, stroke }, at) => (
        <g
          key={fill}
          className="ui-nimbo-ball"
          transform={`translate(${(at - (count - 1) / 2) * APART} -7)`}
        >
          <circle cx="60" cy="3" r="5" fill={fill} stroke={stroke} strokeWidth="1.6" />
        </g>
      ))}
    </g>
  );
}

export const OneBall = () => <Balls count={1} />;
export const TwoBalls = () => <Balls count={2} />;
export const ThreeBalls = () => <Balls count={3} />;
