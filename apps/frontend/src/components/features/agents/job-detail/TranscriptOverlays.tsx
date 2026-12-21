'use client';

// What floats over Chat's transcript, in the column's positioning layer: the
// turn rail beside the text, and the jump notice with Back to bottom above
// the composer.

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
const BACK_TO_BOTTOM_INSET = 16;

/**
 * The Chat column's largest width, shared by the transcript, its composer and
 * the row above the composer. It is 56rem, and where Chat has more room it
 * grows up to 74rem while that leaves 8rem on each side. A percentage here is
 * of Chat's width, not the window's, so the sidebar and the panes beside Chat
 * hold it back too. At 74rem the text inside the column's 1rem padding is as
 * wide as Context's cards (72rem).
 */
export const CHAT_COLUMN_MAX_WIDTH = 'max-w-[clamp(56rem,100%_-_16rem,74rem)]';

/**
 * Whether the turn rail shows: in Chat's own transcript, with no Tasks and
 * subagents window over it, more than one turn to mark, and room and a fine
 * pointer for its marks.
 */
export function showsTurnRail({
  tab,
  showingSubagent,
  activityVisible,
  navigationEntries,
  scroll,
}: {
  tab: JobDetailPanels['tab'];
  showingSubagent: boolean;
  activityVisible: boolean;
  navigationEntries: readonly ConversationTurnNavigationEntry[];
  scroll: {
    viewport: Pick<ConversationScroll['viewport'], 'width' | 'readingHeight' | 'finePointer'>;
  };
}): boolean {
  return (
    tab === 'chat' &&
    !showingSubagent &&
    !activityVisible &&
    navigationEntries.length > 1 &&
    scroll.viewport.width >= RAIL_MIN_COLUMN_WIDTH &&
    scroll.viewport.readingHeight >= RAIL_MIN_READING_HEIGHT &&
    scroll.viewport.finePointer
  );
}

/** The turn rail, centered in the reading band above the composer. */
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
      style={{ bottom: composerHeight }}
    >
      <TurnRail
        entries={navigationEntries}
        activeKey={scroll.activeKey}
        onNavigate={jumpToTurn}
        maxHeightPx={Math.min(RAIL_MAX_HEIGHT, scroll.viewport.readingHeight - RAIL_BAND_MARGIN)}
      />
    </div>
  );
}

/**
 * Where the reader's last jump landed, and Back to bottom, just above the
 * composer and centered on the column. A row's own controls (Show tool call,
 * View execution) sit at its right edge, where Back to bottom used to cover
 * the one scrolled under it.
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
  /** The column leaves the rail its width, as the transcript does. */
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
        className={`mx-auto flex w-full ${CHAT_COLUMN_MAX_WIDTH} flex-col items-center gap-2 ${showRail ? 'pl-4 pr-10' : 'px-4'}`}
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
        {scroll.awayFromBottom ? (
          <BackToBottom hasNewContent={scroll.hasNewContent} onReturn={scroll.returnToBottom} />
        ) : null}
      </div>
    </div>
  );
}
