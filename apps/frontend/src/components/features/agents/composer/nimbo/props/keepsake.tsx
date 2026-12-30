/**
 * A small card that slides down behind its scarf, where a corner of it stays in view
 * (`ui-nimbo-tuck` in nimbo.css). It is cut off along the scarf's upper edge.
 */
export function Keepsake() {
  return (
    <>
      <clipPath id="ui-nimbo-over-scarf">
        <path d="M-20 -60H140V60L95 71Q60 86 26 72L-20 60Z" />
      </clipPath>
      <g clipPath="url(#ui-nimbo-over-scarf)">
        <g className="ui-nimbo-keepsake">
          <g transform="rotate(-9 32 74)">
            <rect
              x="23"
              y="65"
              width="18"
              height="23"
              rx="2.6"
              fill="#FFF"
              stroke="currentColor"
              strokeWidth="2"
            />
            <path d="M27 70.5h10" stroke="#E9B44C" strokeWidth="2.8" strokeLinecap="round" />
          </g>
        </g>
      </g>
    </>
  );
}
