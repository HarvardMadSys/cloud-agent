/**
 * A soft nightcap in the blue of the night, pulled over its curl, which is hidden under it. Its
 * long end flops to the side away from what stands beside Nimbo (its snore, a question, its
 * sweat) and ends in a pale bobble, pale enough to tell from the moon behind it. Its eyes blink
 * slowly under it (`.ui-nimbo-nightcap` in globals.css).
 */
export function Nightcap() {
  return (
    <g className="ui-nimbo-nightcap" strokeLinejoin="round" strokeLinecap="round">
      <path
        d="M84 35C85 22 76 9 59 5C43 2 23 10 18 37L25.5 38.5C28 25 36 17 45 17.5C42 23 41 30 41 37Z"
        fill="#5A6B9C"
        stroke="currentColor"
        strokeWidth="2"
      />
      <path
        d="M72 12Q77 20 77 30M57 6.5Q51 15 49.5 28M34 11Q37.5 14 39 18.5"
        fill="none"
        stroke="#B4C1E2"
        strokeWidth="2.6"
      />
      <path
        d="M40 36Q62 22 84 34Q86 37 84 40Q62 29 42 42Q39 39 40 36Z"
        fill="#5A6B9C"
        stroke="currentColor"
        strokeWidth="2"
      />
      <circle cx="21" cy="42" r="5" fill="#FBF6E6" stroke="currentColor" strokeWidth="1.8" />
    </g>
  );
}
