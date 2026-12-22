import { Fragment, type ReactNode } from 'react';

const URL_IN_TEXT = /(https?:\/\/\S+)/;
/** The scheme with the first part of the host, then each part with the `/` or `.` that ends it. */
const URL_PARTS = /^https?:\/\/[^/.]*[/.]*|[^/.]+[/.]*/g;

function breakable(url: string): ReactNode {
  return url.match(URL_PARTS)?.map((part, index) => (
    <Fragment key={index}>
      {index > 0 && <wbr />}
      {part}
    </Fragment>
  ));
}

/**
 * Text that holds web addresses, or is one. An address too long for its line
 * may break after a slash or a dot, before the browser has to break it inside
 * a word. `<wbr>` adds no character, so the text reads and copies as it was.
 */
export function UrlText({ children }: { children: string }) {
  // `split` puts each address it matched at an odd index.
  return children
    .split(URL_IN_TEXT)
    .map((piece, index) => (
      <Fragment key={index}>{index % 2 === 0 ? piece : breakable(piece)}</Fragment>
    ));
}
