const INK = '#2B3450';

// The two leaves of an open book, the right one and the left: the shape of the app's reasoning
// mark (`conversation/ReasoningMark.tsx`). Each is written out: a `transform` that mirrors one
// would turn it about its own box (`.ui-nimbo svg *` in globals.css).
const LEAVES = [
  'M61 71Q71 65.5 82 64.5Q84.5 64.3 84.5 66.8V85Q84.5 87 82.5 87.4Q71 89 61 93.5Z',
  'M59 71Q49 65.5 38 64.5Q35.5 64.3 35.5 66.8V85Q35.5 87 37.5 87.4Q49 89 59 93.5Z',
];
const LINES =
  'M65.5 75.5q6 -3.2 14 -4.4M65.5 81q6 -3.2 14 -4.4M54.5 75.5q-6 -3.2 -14 -4.4M54.5 81q-6 -3.2 -14 -4.4';

/**
 * An open book it holds up in front of it and reads: its pages face the reader, and its crimson
 * cover shows under them. Its eyes go down to the page (`.ui-nimbo-book` in globals.css).
 */
export function Book() {
  return (
    <g className="ui-nimbo-book" strokeLinejoin="round" strokeLinecap="round">
      <g fill="#A51C30" stroke="#74101F" strokeWidth="2">
        {LEAVES.map((leaf) => (
          <path key={leaf} d={leaf} transform="translate(0 2.6)" />
        ))}
      </g>
      <g fill="#FFF8EA" stroke={INK} strokeWidth="2">
        {LEAVES.map((leaf) => (
          <path key={leaf} d={leaf} />
        ))}
      </g>
      <path d={LINES} fill="none" stroke={INK} strokeWidth="1.5" opacity="0.45" />
    </g>
  );
}
