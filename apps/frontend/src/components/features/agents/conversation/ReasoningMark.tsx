import type { TranslationKey } from '@/lib/i18n/translate';

/** The right leaf of an open book, on a 24px grid whose middle is the spine. */
const LEAF =
  'M12.65 9.1c0-.55.25-1.05.7-1.4 2-1.6 4.4-2.7 7-3.2a1.45 1.45 0 0 1 1.75 1.42v8.9c0 .72-.5 1.32' +
  '-1.2 1.47-2.55.55-4.75 1.55-6.75 3.15-.6.48-1.5.05-1.5-.72Z';

/** An element of its own, for the compositor to turn: a busy page does not hold it up. */
function TurningLeaf() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="currentColor"
      className="ui-reasoning-leaf absolute inset-0 h-4 w-4"
    >
      <path d={LEAF} />
    </svg>
  );
}

/**
 * The mark of reasoning: an open book, as on Harvard's arms.
 *
 * While the agent thinks, three leaves fan over a faint book, which then fills (`ui-reasoning-*` in
 * globals.css). At rest, and under reduced motion, it is drawn filled.
 */
export function ReasoningMark({
  thinking = false,
  className = '',
}: {
  thinking?: boolean;
  /** Its ink, where it is not that of the words beside it. */
  className?: string;
}) {
  return (
    <span
      aria-hidden="true"
      data-reasoning-mark={thinking ? 'thinking' : 'rest'}
      className={`relative block h-4 w-4 shrink-0 ${thinking ? 'ui-reasoning-thinking' : ''} ${className}`}
    >
      <svg viewBox="0 0 24 24" fill="currentColor" className="ui-reasoning-book h-4 w-4">
        <path d={LEAF} />
        <path d={LEAF} transform="matrix(-1 0 0 1 24 0)" />
      </svg>
      {thinking ? (
        // The last one is on top, and leads.
        <>
          <TurningLeaf />
          <TurningLeaf />
          <TurningLeaf />
        </>
      ) : null}
    </span>
  );
}

/**
 * The mark beside what the agent does now: reasoning's own while it thinks, and otherwise a dot, in
 * the blue of everything under way. Either stands in the middle of the place it is given.
 */
export function LiveMark({ said }: { said?: TranslationKey }) {
  if (said === 'liveStatus.waiting') {
    return <ReasoningMark thinking className="ui-icon-in text-accent" />;
  }
  return (
    <span className="h-2 w-2 shrink-0 ui-pulse rounded-full bg-blue-500 motion-reduce:animate-none" />
  );
}
