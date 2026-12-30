import Link from 'next/link';
import { Children, useId, type ReactNode, type Ref } from 'react';

/**
 * A strip of headline figures (`Stat`), divided by hairlines. On a page it has no frame and starts
 * in line with the text; `framed` fills a settings card, cell by cell. `busy` dims figures that
 * are being read again. An outline's strip has no label.
 */
export function StatStrip({
  label,
  framed = false,
  busy,
  children,
}: {
  label?: string;
  framed?: boolean;
  busy?: boolean;
  children: ReactNode;
}) {
  const figures = (
    <dl
      aria-label={label}
      aria-busy={busy}
      data-count={Children.toArray(children).length}
      className={`${framed ? 'ui-stat-cells' : 'ui-stat-figures'} transition-opacity motion-reduce:transition-none ${busy ? 'opacity-60' : ''}`}
    >
      {children}
    </dl>
  );
  return framed ? figures : <div className="ui-stat-strip">{figures}</div>;
}

/** A press anywhere on the figure, its label and its note. */
const PRESSED =
  "decoration-1 underline-offset-4 after:absolute after:-inset-y-1 after:inset-x-1.5 after:rounded-md after:content-[''] hover:underline focus-visible:outline-none focus-visible:after:outline focus-visible:after:outline-2 focus-visible:after:outline-focus";

/**
 * One headline figure: what it counts, the figure, and a note under it. `unit` is set small beside
 * its number and never broken inside; `words` marks a value that is a phrase, set smaller than a
 * number. With `href`, for a figure that has a list behind it, all three together are the link;
 * with `onOpen`, the button that opens a dialog with more.
 */
export function Stat({
  label,
  value,
  unit,
  note,
  words = false,
  href,
  onOpen,
  opener,
  title,
}: {
  label: ReactNode;
  value: ReactNode;
  unit?: ReactNode;
  note?: ReactNode;
  words?: boolean;
  href?: string;
  onOpen?: () => void;
  /** The button of `onOpen`. */
  opener?: Ref<HTMLButtonElement>;
  /** What a link or button says under the pointer, such as the exact figure of a shortened one. */
  title?: string;
}) {
  const id = useId();
  const pressed = {
    id: `${id}value`,
    title,
    'aria-labelledby': `${id}label ${id}value${unit ? ` ${id}unit` : ''}`,
    className: PRESSED,
  };
  return (
    <div className={`min-w-0 ${href || onOpen ? 'relative' : ''}`}>
      <dt id={`${id}label`} className="text-pretty text-[13px] leading-5 text-secondary">
        {label}
      </dt>
      <dd
        className={`mt-0.5 break-words leading-7 text-foreground ${
          words
            ? 'text-[15px] font-medium'
            : 'text-[1.375rem] font-semibold tracking-[-0.02em] tabular-nums'
        }`}
      >
        {href ? (
          <Link {...pressed} href={href} prefetch={false}>
            {value}
          </Link>
        ) : onOpen ? (
          <button {...pressed} ref={opener} type="button" aria-haspopup="dialog" onClick={onOpen}>
            {value}
          </button>
        ) : (
          value
        )}
        {unit ? (
          <>
            {' '}
            <span
              id={`${id}unit`}
              className="whitespace-nowrap text-[13px] font-medium leading-none tracking-normal text-secondary"
            >
              {unit}
            </span>
          </>
        ) : null}
      </dd>
      {note ? (
        <dd
          title={typeof note === 'string' ? note : undefined}
          className="mt-0.5 text-pretty text-[13px] leading-5 text-secondary"
        >
          {note}
        </dd>
      ) : null}
    </div>
  );
}
