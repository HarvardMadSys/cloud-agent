'use client';

import { useLayoutEffect, useRef, useState } from 'react';

/**
 * Whether the text in `line` is cut, and the language it is marked in, for the same text elsewhere.
 */
export function useCut(text: string) {
  const line = useRef<HTMLSpanElement>(null);
  const [cut, setCut] = useState(false);
  const [lang, setLang] = useState<string | undefined>();
  useLayoutEffect(() => {
    const element = line.current;
    if (!element) return undefined;
    setLang(element.closest('[lang]')?.getAttribute('lang') ?? undefined);
    const measure = () => setCut(element.scrollWidth > element.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [text]);
  return { line, cut, lang };
}
