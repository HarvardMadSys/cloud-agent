/** The widths, of the nearest container, from which a figure has room to be written in full. */
const ROOM = {
  /** A day's bar, or a column of a ranking. */
  column: {
    full: 'hidden [@container(min-width:40rem)]:inline',
    short: '[@container(min-width:40rem)]:hidden',
  },
  /** One of the headline's four figures. */
  headline: {
    full: 'hidden [@container(min-width:52rem)]:inline',
    short: '[@container(min-width:52rem)]:hidden',
  },
};

/** A figure in full, or `short` where there is no room. The full one is then in a tooltip. */
export function FittedFigure({
  full,
  short,
  room = 'column',
}: {
  full: string;
  short: string;
  room?: keyof typeof ROOM;
}) {
  if (full === short) return full;
  return (
    <>
      <span className={ROOM[room].full}>{full}</span>
      <span className={ROOM[room].short}>{short}</span>
    </>
  );
}
