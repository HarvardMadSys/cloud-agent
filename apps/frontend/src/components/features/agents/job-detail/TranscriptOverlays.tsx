'use client';

// What floats over Chat's transcript, in the column's positioning layer: the
// turn rail beside the text with Back to bottom under it, and the jump notice
// above the composer. Without the rail, Back to bottom sits on the composer
// (`ComposerBackToBottom`).

import { ExitGhost } from '@/lib/exitGhost';
import type { ConversationTurnNavigationEntry } from '../conversation/conversationTurnNavigation';
import { BackToBottom, TurnRail } from '../conversation/TurnNavigator';
import type { useConversationScroll } from '../conversation/useConversationScroll';
import type { JobDetailPanels } from './useJobDetailPanels';

type ConversationScroll = ReturnType<typeof useConversationScroll>;

// The rail needs room to sit beside the text rather than over it, and a band
// tall enough that its marks mean something. Otherwise the transcript keeps
// its normal scrolling, without adding a second navigation surface.
const RAIL_MIN_COLUMN_WIDTH = 720;
const RAIL_MIN_READING_HEIGHT = 200;
const RAIL_MAX_HEIGHT = 420;
const RAIL_BAND_MARGIN = 64;
/** Back to bottom's gap above the composer, and its size (`BackToBottom`). */
const BACK_TO_BOTTOM_INSET = 16;
const BACK_TO_BOTTOM_SIZE = 32;
/**
 * Back to bottom's distance from the right edge of Chat's scroller, which puts
 * it inside the rail's 2.5rem gutter with 4px to spare on each side.
 */
const BACK_TO_BOTTOM_RIGHT = 4;
/** The rail's band ends above Back to bottom, which shares its gutter. */
const RAIL_BAND_BOTTOM = BACK_TO_BOTTOM_INSET + BACK_TO_BOTTOM_SIZE;

/**
 * The Chat column's largest width, shared by the transcript, its composer and
 * the row above the composer: 48rem, at every width of Chat. The prompt, the
 * reply and the box the next message is written in share one pair of edges,
 * and a line of prose stays a length that reads easily (CHAT_PROSE_MEASURE).
 * Code and tables wider than the column scroll inside it; the workspace
 * panel is where a diff or a file is read at full width.
 */
export const CHAT_COLUMN_MAX_WIDTH = 'max-w-[48rem]';

// From this width of Chat (64rem: the 48rem column and 8rem on each side), the
// column has at least 8rem free on its right. The rail, 2rem wide and 0.75rem
// from Chat's edge, then sits beside the column.
const RAIL_BESIDE_COLUMN_FROM = 64 * 16;

/**
 * The Chat column's side padding. Where the column reaches the rail, it keeps
 * 2.5rem on the right so the text runs under neither the marks nor Back to
 * bottom below them; once the rail is in the margin beside it, both sides take
 * the usual 1rem.
 */
export function chatColumnPadding(showRail: boolean, chatWidth: number): string {
  return showRail && chatWidth < RAIL_BESIDE_COLUMN_FROM ? 'pl-4 pr-10' : 'px-4';
}

/**
 * How far a reply's prose runs in Chat, as `--prose-measure`, which Markdown's
 * paragraphs, lists, headings and quotes stop at: 46rem, the text width of
 * the 48rem column, so prose, code and tables end on the same edge.
 */
export const CHAT_PROSE_MEASURE = '[--prose-measure:46rem]';

/**
 * Whether the turn rail shows: in Chat's own transcript, with more than one
 * turn to mark, and room and a fine pointer for its marks. The panes beside
 * the transcript narrow it and leave the rail its own edge.
 */
export function showsTurnRail({
  tab,
  showingSubagent,
  navigationEntries,
  scroll,
}: {
  tab: JobDetailPanels['tab'];
  showingSubagent: boolean;
  navigationEntries: readonly ConversationTurnNavigationEntry[];
  scroll: {
    viewport: Pick<ConversationScroll['viewport'], 'width' | 'readingHeight' | 'finePointer'>;
  };
}): boolean {
  return (
    tab === 'chat' &&
    !showingSubagent &&
    navigationEntries.length > 1 &&
    scroll.viewport.width >= RAIL_MIN_COLUMN_WIDTH &&
    scroll.viewport.readingHeight >= RAIL_MIN_READING_HEIGHT &&
    scroll.viewport.finePointer
  );
}

/** The turn rail, centered in the reading band above the composer and Back to bottom. */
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
 * Where the reader's last jump landed, centered on the column just above the
 * composer, and, with the rail, Back to bottom at the same height under the
 * rail, in its gutter at the right (`chatColumnPadding`). Centered over the
 * column it covered the text it sat on; at the column's right edge it covered
 * a row's own controls (Show tool call, View execution) as they scrolled under
 * it. The gutter holds neither.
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
  /** The column leaves the rail its width, as the transcript does; Back to bottom sits under it. */
  showRail: boolean;
  navigationNotice: string;
}) {
  return (
    <div
      className="pointer-events-none absolute left-0 z-0 w-full max-w-full"
      style={{
        bottom: composerHeight + BACK_TO_BOTTOM_INSET,
        // Match the scroller's usable width, including when a native
        // scrollbar occupies space beside the conversation.
        width: scroll.viewport.width || undefined,
      }}
    >
      <div
        className={`mx-auto flex w-full ${CHAT_COLUMN_MAX_WIDTH} justify-center ${chatColumnPadding(showRail, scroll.viewport.width)}`}
      >
        {/* One live region for both answers: where a jump landed, and
          when it could not land at all. It is always in the DOM, since
          a region added at the same moment as its text announces
          nothing. */}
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
      {scroll.awayFromBottom && showRail ? (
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
 * Back to bottom without the rail: at the right end of the composer's top
 * edge, in a band of the page's surface that the sticky composer
 * (`JobComposer`) extends upward while the end is out of view. The transcript
 * scrolls under the band as it does under the composer, so the button covers
 * none of its text, and the column needs no gutter for it. The band is part
 * of the scroller, so a wheel over it still scrolls the transcript, and it is
 * not measured as the composer: the reading position does not move when it
 * comes and goes.
 */
export function ComposerBackToBottom({
  tab,
  showRail,
  scroll,
}: {
  tab: JobDetailPanels['tab'];
  /** With the rail, Back to bottom sits under it instead (`BackToBottomOverlay`). */
  showRail: boolean;
  scroll: Pick<ConversationScroll, 'awayFromBottom' | 'hasNewContent' | 'returnToBottom'>;
}) {
  if (tab !== 'chat' || showRail || !scroll.awayFromBottom) return null;
  return (
    <div className="ui-enter absolute inset-x-0 bottom-full flex justify-end bg-surface px-1 pt-2">
      <BackToBottom hasNewContent={scroll.hasNewContent} onReturn={scroll.returnToBottom} />
      <ExitGhost />
    </div>
  );
}
