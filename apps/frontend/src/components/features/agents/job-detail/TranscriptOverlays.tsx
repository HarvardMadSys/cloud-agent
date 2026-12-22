'use client';

// What floats over Chat's transcript: the turn rail beside the text with Back to bottom under it,
// and the jump notice above the composer.

import { ExitGhost } from '@/lib/exitGhost';
import type { ConversationTurnNavigationEntry } from '../conversation/conversationTurnNavigation';
import { BackToBottom, TurnRail } from '../conversation/TurnNavigator';
import type { useConversationScroll } from '../conversation/useConversationScroll';
import type { JobDetailPanels } from './useJobDetailPanels';

type ConversationScroll = ReturnType<typeof useConversationScroll>;

// The rail needs room beside the text, and a band tall enough that its marks mean something.
const RAIL_MIN_COLUMN_WIDTH = 720;
const RAIL_MIN_READING_HEIGHT = 200;
const RAIL_MAX_HEIGHT = 420;
const RAIL_BAND_MARGIN = 64;
/** Back to bottom's gap above the composer, and its size (`BackToBottom`). */
const BACK_TO_BOTTOM_INSET = 16;
const BACK_TO_BOTTOM_SIZE = 32;
/** Puts Back to bottom inside the rail's 2.5rem gutter with 4px to spare on each side. */
const BACK_TO_BOTTOM_RIGHT = 4;
/** The rail's band ends above Back to bottom, which shares its gutter. */
const RAIL_BAND_BOTTOM = BACK_TO_BOTTOM_INSET + BACK_TO_BOTTOM_SIZE;

/**
 * The Chat column's largest width, shared by the transcript and its composer so that they share
 * one pair of edges.
 */
export const CHAT_COLUMN_MAX_WIDTH = 'max-w-[48rem]';

// From this width of Chat in rem (the 48rem column and 2.5rem on each side) the column's own margin
// holds Back to bottom.
const BACK_TO_BOTTOM_BESIDE_FROM_REM = 53;

/** Whether Back to bottom has a place beside the text: the rail's gutter or the column's margin. */
export function backToBottomBeside(
  showRail: boolean,
  { width, rem }: Pick<ConversationScroll['viewport'], 'width' | 'rem'>,
): boolean {
  return showRail || width >= BACK_TO_BOTTOM_BESIDE_FROM_REM * rem;
}

// From this width of Chat the column has at least 8rem free on its right, and the rail sits beside
// it.
const RAIL_BESIDE_COLUMN_FROM = 64 * 16;

/**
 * Where the column reaches the rail, it keeps 2.5rem on the right so the text runs under neither
 * the marks nor Back to bottom.
 */
export function chatColumnPadding(showRail: boolean, chatWidth: number): string {
  return showRail && chatWidth < RAIL_BESIDE_COLUMN_FROM ? 'pl-4 pr-10' : 'px-4';
}

/**
 * How far a reply's prose runs: the text width of the 48rem column, so prose, code and tables end
 * on the same edge.
 */
export const CHAT_PROSE_MEASURE = '[--prose-measure:46rem]';

export function showsTurnRail({
  tab,
  showingSubagent,
  navigationEntries,
  sending = false,
  scroll,
}: {
  tab: JobDetailPanels['tab'];
  showingSubagent: boolean;
  navigationEntries: readonly ConversationTurnNavigationEntry[];
  /** A message is starting the next turn, which counts already. */
  sending?: boolean;
  scroll: {
    viewport: Pick<ConversationScroll['viewport'], 'width' | 'readingHeight' | 'finePointer'>;
  };
}): boolean {
  return (
    tab === 'chat' &&
    !showingSubagent &&
    navigationEntries.length + (sending ? 1 : 0) > 1 &&
    scroll.viewport.width >= RAIL_MIN_COLUMN_WIDTH &&
    scroll.viewport.readingHeight >= RAIL_MIN_READING_HEIGHT &&
    scroll.viewport.finePointer
  );
}

export function TurnRailOverlay({
  navigationEntries,
  scroll,
  jumpToTurn,
  composerHeight,
}: {
  navigationEntries: ConversationTurnNavigationEntry[];
  scroll: Pick<ConversationScroll, 'activeKey' | 'viewport'>;
  jumpToTurn: (key: string) => void;
  composerHeight: number;
}) {
  return (
    <div
      className="pointer-events-none absolute right-3 top-0 z-0 flex flex-col justify-center"
      style={{ bottom: composerHeight + RAIL_BAND_BOTTOM }}
    >
      <TurnRail
        entries={navigationEntries}
        activeKey={scroll.activeKey}
        onNavigate={jumpToTurn}
        maxHeightPx={Math.min(
          RAIL_MAX_HEIGHT,
          scroll.viewport.readingHeight - RAIL_BAND_BOTTOM - RAIL_BAND_MARGIN,
        )}
      />
    </div>
  );
}

/**
 * Where the reader's last jump landed, centered above the composer, and, where it has a place
 * beside the text (`backToBottomBeside`), Back to bottom, which there covers no text and no row's
 * controls.
 */
export function BackToBottomOverlay({
  scroll,
  composerHeight,
  showRail,
  navigationNotice,
}: {
  scroll: Pick<
    ConversationScroll,
    'viewport' | 'unavailableKey' | 'awayFromBottom' | 'hasNewContent' | 'returnToBottom'
  >;
  composerHeight: number;
  showRail: boolean;
  navigationNotice: string;
}) {
  return (
    <div
      className="pointer-events-none absolute left-0 z-0 w-full max-w-full"
      style={{
        bottom: composerHeight + BACK_TO_BOTTOM_INSET,
        // The scroller's usable width, without a native scrollbar.
        width: scroll.viewport.width || undefined,
      }}
    >
      <div
        className={`mx-auto flex w-full ${CHAT_COLUMN_MAX_WIDTH} justify-center ${chatColumnPadding(showRail, scroll.viewport.width)}`}
      >
        {/* Always in the DOM, since a live region added at the same moment as its text
            announces nothing. */}
        <p
          role="status"
          aria-live="polite"
          className={
            scroll.unavailableKey === null
              ? 'sr-only'
              : 'rounded-full bg-white/95 px-3 py-1 text-xs text-gray-600 shadow-card dark:bg-gray-900/95 dark:text-gray-300'
          }
        >
          {navigationNotice}
        </p>
      </div>
      {scroll.awayFromBottom && backToBottomBeside(showRail, scroll.viewport) ? (
        // Over the page and taking no room, so it can grow in and fade out.
        <div
          className="ui-pop absolute bottom-0 origin-bottom"
          style={{ right: BACK_TO_BOTTOM_RIGHT }}
        >
          <BackToBottom hasNewContent={scroll.hasNewContent} onReturn={scroll.returnToBottom} />
          <ExitGhost />
        </div>
      ) : null}
    </div>
  );
}

/**
 * Back to bottom in a Chat with no room beside the text: over the transcript, on the composer's top
 * edge. Its row is transparent and takes no pointer, so only the button covers anything. The row is
 * not measured as the composer, so the reading position does not move when it comes and goes.
 */
export function ComposerBackToBottom({
  tab,
  showRail,
  scroll,
}: {
  tab: JobDetailPanels['tab'];
  showRail: boolean;
  scroll: Pick<
    ConversationScroll,
    'viewport' | 'awayFromBottom' | 'hasNewContent' | 'returnToBottom'
  >;
}) {
  if (tab !== 'chat' || !scroll.awayFromBottom) return null;
  // `BackToBottomOverlay` has it.
  if (backToBottomBeside(showRail, scroll.viewport)) return null;
  return (
    <div className="ui-enter pointer-events-none absolute inset-x-0 bottom-full flex justify-end px-1">
      <BackToBottom hasNewContent={scroll.hasNewContent} onReturn={scroll.returnToBottom} />
      <ExitGhost />
    </div>
  );
}
