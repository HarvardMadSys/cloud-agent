// Where the Chat transcript's turns and rows are, read from the page.
//
// This is the expensive half of keeping a reader in place: one layout query for
// every row of every mounted turn. `useConversationScroll` decides when an
// answer is worth that; this module only does the reading.

/** One turn's anchor, in the scroll container's content coordinates. */
export interface TurnBox {
  key: string;
  top: number;
  element: HTMLElement;
}

/** One rendered row's anchor, in the scroll container's content coordinates. */
export interface BlockBox {
  key: string;
  top: number;
}

/** Distance from the top of the container to an element inside it, in content coordinates. */
function contentTop(element: HTMLElement, container: HTMLElement): number {
  return (
    element.getBoundingClientRect().top -
    container.getBoundingClientRect().top +
    container.scrollTop
  );
}

/** Every turn and every row a reader can see in `container`, in document order. */
export function measureTranscript(container: HTMLElement): {
  turns: TurnBox[];
  blocks: BlockBox[];
} {
  const turns: TurnBox[] = [];
  for (const element of container.querySelectorAll<HTMLElement>('[data-turn-key]')) {
    const key = element.dataset.turnKey;
    if (key) turns.push({ key, top: contentTop(element, container), element });
  }
  const blocks: BlockBox[] = [];
  for (const element of container.querySelectorAll<HTMLElement>('[data-block-key]')) {
    if (element.closest('[hidden]')) continue;
    const key = element.dataset.blockKey;
    if (key) blocks.push({ key, top: contentTop(element, container) });
  }
  return { turns, blocks };
}
