/** Where the five petals sit around the middle, which is at 44, 20. */
const PETALS = [
  [44, 15.8],
  [48, 18.7],
  [46.5, 23.4],
  [41.5, 23.4],
  [40, 18.7],
];

/** A small flower beside its curl. */
export function Flower() {
  return (
    <g className="ui-nimbo-flower">
      <path d="M44 33v-9" fill="none" stroke="#5E9E7C" strokeWidth="2.2" strokeLinecap="round" />
      <g fill="#F2C063" stroke="#C9922E" strokeWidth="1">
        {PETALS.map(([x, y]) => (
          <circle key={`${x} ${y}`} cx={x} cy={y} r="2.9" />
        ))}
      </g>
      <circle cx="44" cy="20" r="2.3" fill="#A51C30" />
    </g>
  );
}
