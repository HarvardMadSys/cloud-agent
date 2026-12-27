/** Where each sheet lies, from the bottom of the pile: its left edge, and how far it leans. */
const SHEETS = [
  [112, 0],
  [114, -1.5],
  [111, 1.5],
  [113.5, -1],
  [111.5, 2],
  [114, -2.5],
];
const THICK = 5;

/**
 * A pile of papers on the edge of the box beside it, up to its eyes: more work than it has hands
 * for. It stands still behind Nimbo, which puffs on in front of it.
 */
export function Papers() {
  return (
    <g className="ui-nimbo-papers" stroke="currentColor" strokeWidth="2" strokeLinejoin="round">
      {SHEETS.map(([x, lean], at) => {
        const y = 84.5 - (at + 1) * THICK;
        return (
          <rect
            key={x}
            x={x}
            y={y}
            width="25"
            height={THICK}
            rx="1.2"
            fill="#FFF"
            transform={`rotate(${lean} ${x + 12.5} ${y + THICK / 2})`}
          />
        );
      })}
      <path d="M132 49v8" stroke="#A51C30" strokeWidth="2.8" strokeLinecap="round" />
    </g>
  );
}
