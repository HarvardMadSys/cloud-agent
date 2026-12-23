'use client';

// A run's last message on its outcome card: a few lines, and the rest behind Show more.

import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import { Markdown } from '@/components/ui/Markdown';
import { scrollerOf } from '@/lib/geometry';
import { fadeInPlace } from '@/lib/glide';

const FOCUSABLE = 'a[href], button, input, select, textarea, [tabindex="0"]';

/** Take what lies below the cut of `box` out of the tab order. Returns the way back. */
function skipBelowCut(box: HTMLElement): () => void {
  const cut = box.getBoundingClientRect().bottom;
  const hidden = [...box.querySelectorAll<HTMLElement>(FOCUSABLE)]
    .filter((node) => node.getBoundingClientRect().bottom > cut)
    .map((node) => ({ node, before: node.getAttribute('tabindex') }));
  for (const { node } of hidden) node.setAttribute('tabindex', '-1');
  return () => {
    for (const { node, before } of hidden) {
      if (before === null) node.removeAttribute('tabindex');
      else node.setAttribute('tabindex', before);
    }
  };
}

/** Whether `part` holds words of its own, and not only other parts. */
function hasWords(part: Element): boolean {
  return [...part.childNodes].some(
    (node) => node.nodeType === Node.TEXT_NODE && node.nodeValue?.trim(),
  );
}

/**
 * The parts of `box` in view that start below `cut`, each as large as it can be. A paragraph the
 * cut runs through is left as it is: half of it was there.
 */
function partsBelow(box: Element, cut: number): HTMLElement[] {
  return [...box.children].flatMap((part) => {
    const { top, bottom } = part.getBoundingClientRect();
    if (!(part instanceof HTMLElement) || bottom <= cut || top >= window.innerHeight) return [];
    const [below, words] = [top >= cut - 1, hasWords(part)];
    if (below && (words || bottom <= window.innerHeight || !part.firstElementChild)) return [part];
    return words ? [] : partsBelow(part, cut);
  });
}

/** Whether the list goes on after the run of this card: what follows then slides down over it. */
function goesOn(box: HTMLElement): boolean {
  const last = [...(scrollerOf(box)?.querySelectorAll('[data-turn-job]') ?? [])].at(-1);
  return Boolean(last && box.compareDocumentPosition(last) & Node.DOCUMENT_POSITION_FOLLOWING);
}

export function OutcomeMessage({ text, onFold }: { text: string; onFold?: () => void }) {
  const t = useT();
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [cut, setCut] = useState(false);
  /** How much of the message was shown when Show more was pressed. */
  const shown = useRef<number | null>(null);

  // What Show more reveals fades in; the lines that were there stay as they are.
  useLayoutEffect(() => {
    const [node, height] = [box.current, shown.current];
    shown.current = null;
    if (!node || height === null || !expanded) return;
    const parts = partsBelow(node, node.getBoundingClientRect().top + height);
    const crossed = parts.length > 0 && goesOn(node);
    for (const part of parts) fadeInPlace(part, crossed);
  }, [expanded]);

  useEffect(() => {
    const node = box.current;
    if (!node || expanded) return undefined;
    let restore = () => {};
    const measure = () => {
      restore();
      const isCut = node.scrollHeight > node.clientHeight + 1;
      restore = isCut ? skipBelowCut(node) : () => {};
      setCut(isCut);
    };
    measure();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    // The box stops growing at its limit, so the text inside is watched as well.
    observer?.observe(node);
    if (node.firstElementChild) observer?.observe(node.firstElementChild);
    return () => {
      observer?.disconnect();
      restore();
    };
  }, [expanded, text]);

  return (
    <>
      <div
        ref={box}
        id={id}
        className={`mt-1 leading-relaxed text-gray-700 dark:text-gray-300 ${
          expanded ? '' : 'max-h-40 overflow-hidden'
        }`}
      >
        <div>
          <Markdown text={text} />
        </div>
      </div>
      {cut ? (
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={id}
          onClick={() => {
            onFold?.();
            shown.current = box.current?.getBoundingClientRect().height ?? null;
            setExpanded(!expanded);
          }}
          className="ui-focus-ring mt-1 rounded px-1 py-0.5 text-secondary ui-press hover:text-foreground"
        >
          {t(expanded ? 'trajectory.outcomeCard.showLess' : 'trajectory.outcomeCard.showMore')}
        </button>
      ) : null}
    </>
  );
}
