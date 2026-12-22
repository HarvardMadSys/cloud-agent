'use client';

// A run's last message on its outcome card: a few lines, and the rest behind
// Show more when there is more.

import { useEffect, useId, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import { Markdown } from '@/components/ui/Markdown';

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

export function OutcomeMessage({ text, onFold }: { text: string; onFold?: () => void }) {
  const t = useT();
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [cut, setCut] = useState(false);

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
