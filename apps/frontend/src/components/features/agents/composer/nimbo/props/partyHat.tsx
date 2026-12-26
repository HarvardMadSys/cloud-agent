/** A small party hat, tipped to the side away from its curl. */
export function PartyHat() {
  return (
    <g className="ui-nimbo-party-hat" strokeLinejoin="round" strokeLinecap="round">
      <path d="M33 37L41 5L59 29Z" fill="#A51C30" stroke="#74101F" strokeWidth="2" />
      <path d="M39 22.5L46 17M37.5 30L51.5 22.5" fill="none" stroke="#F2C063" strokeWidth="3" />
      <path d="M33 37Q45 30 59 29" fill="none" stroke="#F2C063" strokeWidth="3.4" />
      <circle cx="41" cy="5" r="4.2" fill="#F2C063" stroke="#C9922E" strokeWidth="1.6" />
    </g>
  );
}
