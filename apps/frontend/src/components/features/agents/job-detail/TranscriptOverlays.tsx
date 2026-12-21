'use client';

// What floats over Chat's transcript, in the column's positioning layer: the
// turn rail and Back to bottom in the gutter beside the text, and the jump
// notice above the composer.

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
 * it inside the column's 2.5rem gutter with 4px to spare on each side.
 */
const BACK_TO_BOTTOM_RIGHT = 4;
/** The rail's band ends above Back to bottom, which shares its gutter. */
const RAIL_BAND_BOTTOM = BACK_TO_BOTTOM_INSET + BACK_TO_BOTTOM_SIZE;

/**
 * The Chat column's largest width, shared by the transcript, its composer and
 * the row above the composer. It is 56rem, and where Chat has more room it
 * grows up to 74rem while that leaves 8rem on each side. A percentage here is
 * of Chat's width, not the window's, so the sidebar and the panes beside Chat
 * hold it back too. At 74rem the room inside the column's 1rem padding has
 * the edges of Context's cards (72rem), which code blocks fill and prose stops
 * short of (CHAT_PROSE_MEASURE).
 */
export const CHAT_COLUMN_MAX_WIDTH = 'max-w-[clamp(56rem,100%_-_16rem,74rem)]';

// From this width of Chat (72rem: a 56rem column and 8rem on each side), the
// column has at least 8rem free on its right (CHAT_COLUMN_MAX_WIDTH). The
// rail, 2rem wide and 0.75rem from Chat's edge, then sits beside the column.
const RAIL_BESIDE_COLUMN_FROM = 72 * 16;
// From this width of Chat (a 56rem column and 1.5rem on each side), the
// column's 1rem of padding and the 1.5rem beside it make the 2.5rem gutter
// Back to bottom needs.
const BACK_TO_BOTTOM_BESIDE_COLUMN_FROM = 56 * 16 + 48;

/**
 * The Chat column's side padding. Where the column reaches the rail, or comes
 * within 1.5rem of Chat's right edge, it keeps 2.5rem on the right: a gutter
 * for the rail and Back to bottom, so neither covers the text. Elsewhere both
 * sides take the usual 1rem, and the rail and Back to bottom sit in the margin
 * beside the column.
 *
 * `--chat-gutter` is the gutter's width beyond the usual 1rem. The composer,
 * below both, reaches across it (`JobComposer`), so it keeps its width, and its
 * controls their row, whether or not the column has the gutter.
 */
export function chatColumnPadding(showRail: boolean, chatWidth: number): string {
  const gutterBelow = showRail ? RAIL_BESIDE_COLUMN_FROM : BACK_TO_BOTTOM_BESIDE_COLUMN_FROM;
  return chatWidth < gutterBelow ? 'pl-4 pr-10 [--chat-gutter:1.5rem]' : 'px-4';
}

/**
 * How far a reply's prose runs in Chat, as `--prose-measure`, which Markdown's
 * paragraphs, lists, headings and quotes stop at: 54rem, the text width of a
 * 56rem column. Lines of prose get no longer in a wider column, which gives
 * its extra room to code, tables and tool calls.
 */
export const CHAT_PROSE_MEASURE = '[--prose-measure:54rem]';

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
 * composer, and Back to bottom at the same height in the gutter at the right
 * (`chatColumnPadding`). Centered over the column it covered the text it sat
 * on; at the column's right edge it covered a row's own controls (Show tool
 * call, View execution) as they scrolled under it. The gutter holds neither.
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
      {scroll.awayFromBottom ? (
        <div className="absolute bottom-0" style={{ right: BACK_TO_BOTTOM_RIGHT }}>
          <BackToBottom hasNewContent={scroll.hasNewContent} onReturn={scroll.returnToBottom} />
        </div>
      ) : null}
    </div>
  );
}
