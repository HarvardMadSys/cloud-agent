export type ConversationScrollMode = 'following' | 'reading' | 'jumping';

export interface ViewportMetrics {
  width: number;
  /** Height above the sticky composer: what a reader can actually see. */
  readingHeight: number;
  /** Height the sticky composer covers at the foot of the viewport. */
  composerHeight: number;
  /** The root font size, in px: Chat's column is sized in rem. */
  rem: number;
}

interface ConversationScrollViewport extends ViewportMetrics {
  /** Whether the pointer is precise enough for the rail's thin marks. */
  finePointer: boolean;
}

export interface ConversationScrollOptions {
  /** Turn anchors in transcript order. Their keys are the rail's entries. */
  turnKeys: readonly string[];
  /** Identity of the conversation on screen; a change resets the position. */
  conversationKey: string;
  /** False while another view occupies the transcript region. */
  active?: boolean;
  /**
   * The answer is there and its reader has not seen it: the conversation opens at the answer's
   * first line in place of its end. Until it is true the conversation is at its end.
   */
  startAtAnswer?: boolean;
  /** False once no run adds to the transcript: a disclosure pressed there always holds still. */
  live?: boolean;
}

export interface ConversationScroll {
  containerRef: (element: HTMLElement | null) => void;
  /** The sticky composer, whose height is not part of the reading area. */
  composerRef: (element: HTMLElement | null) => void;
  viewport: ConversationScrollViewport;
  /** Turn the reader is on, or null before the first measurement. */
  activeKey: string | null;
  mode: ConversationScrollMode;
  /** True while the transcript's end is off screen. */
  awayFromBottom: boolean;
  /** New content arrived while the reader was away from the end. */
  hasNewContent: boolean;
  /** Turn whose jump found nothing to land on; cleared by the next jump. */
  unavailableKey: string | null;
  jumpToTurn: (key: string) => void;
  returnToBottom: () => void;
  /** Follow the newest content again, after the reader's own turn lands. */
  followLatest: () => void;
  /** Hold the current position as a reading position, whatever it was before. */
  holdReading: () => void;
}
