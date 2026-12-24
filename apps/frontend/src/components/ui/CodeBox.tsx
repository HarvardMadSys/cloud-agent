'use client';

import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';

/** Some eight lines, among other things, or some sixteen where it is what the reader came for. */
const HEIGHTS = { sm: 'max-h-40', md: 'max-h-80' };

/**
 * A script, an output or a record as it was written, in a box that scrolls once it is too long.
 * It is then a stop for Tab, so that the arrow keys can scroll it.
 */
export function CodeBox({
  label,
  height = 'md',
  className = '',
  children,
}: {
  /** What the text is, for assistive technology. */
  label: string;
  height?: keyof typeof HEIGHTS;
  /** Its margin, or `break-all` for output that is one long run of characters. */
  className?: string;
  children: ReactNode;
}) {
  const box = useRef<HTMLPreElement>(null);
  const [scrolls, setScrolls] = useState(false);
  useLayoutEffect(() => {
    const pre = box.current;
    if (!pre) return undefined;
    const measure = () =>
      setScrolls(pre.scrollHeight > pre.clientHeight || pre.scrollWidth > pre.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(pre);
    return () => observer.disconnect();
  }, [children]);
  return (
    <pre
      ref={box}
      role="group"
      aria-label={label}
      // Still focusable once it fits: a resize then takes no focus away.
      tabIndex={scrolls ? 0 : -1}
      className={`ui-focus-ring min-w-0 overflow-auto whitespace-pre-wrap break-words rounded-md border border-border bg-surface-muted px-2.5 py-2 text-left font-mono text-[12px] leading-relaxed text-foreground ${HEIGHTS[height]} ${className}`}
    >
      {children}
    </pre>
  );
}
