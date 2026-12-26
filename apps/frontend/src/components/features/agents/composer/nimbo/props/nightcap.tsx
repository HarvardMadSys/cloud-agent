/**
 * A soft nightcap over the side of its curl: the cap flops to the right and ends in a pompom.
 * Its eyes blink slowly under it (`.ui-nimbo-nightcap` in globals.css).
 */
export function Nightcap() {
  return (
    <g className="ui-nimbo-nightcap" strokeLinejoin="round" strokeLinecap="round">
      <path
        d="M45 31C46 15 58 5 72 7C87 9 98 21 102 37C95 29 87 26 82 33Z"
        fill="#A51C30"
        stroke="#74101F"
        strokeWidth="2"
      />
      <path
        d="M55 13Q64 18 67 27M71 8.5Q80 14 83 26"
        fill="none"
        stroke="#D9707F"
        strokeWidth="2.4"
      />
      <path
        d="M42 31Q62 19 84 31Q86 35 83 38Q62 27 43 38Q40 35 42 31Z"
        fill="#F6DADF"
        stroke="#74101F"
        strokeWidth="2"
      />
      <circle cx="103" cy="40" r="5.2" fill="#FFF" stroke="currentColor" strokeWidth="2" />
    </g>
  );
}
