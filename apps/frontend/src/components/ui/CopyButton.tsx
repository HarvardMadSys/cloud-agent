'use client';

import { useRef, type ComponentPropsWithoutRef } from 'react';

import { announce } from '@/lib/announce';
import { useMountedRef } from '@/lib/useMountedRef';
import { buttonClass } from './Button';
import { useCopy } from './CopyFeedback';
import { CrossfadeLabel } from './CrossfadeLabel';

interface CopyButtonProps extends Omit<
  ComponentPropsWithoutRef<'button'>,
  'type' | 'onClick' | 'onCopy' | 'children'
> {
  text: string;
  label: string;
  /** Takes the label's place once it has copied. */
  copiedLabel: string;
  /** What a screen reader hears then. */
  said?: string;
  /** Whether the text reached the clipboard: where it did not, the page says what to do instead. */
  onCopy?: (copied: boolean) => void;
}

/**
 * Copies `text` and says so in its own place. What it says is about the text it offers: when
 * another takes its place, a copy of the one before is no longer confirmed.
 */
export function CopyButton({
  text,
  label,
  copiedLabel,
  said = copiedLabel,
  onCopy,
  className = buttonClass('secondary'),
  ...button
}: CopyButtonProps) {
  const { state, copy } = useCopy();
  const mounted = useMountedRef();
  const offered = useRef(text);
  offered.current = text;
  const taken = useRef<string | null>(null);
  const copied = state === 'copied' && taken.current === text;
  const press = async () => {
    taken.current = text;
    const done = await copy(text);
    if (!mounted.current || offered.current !== text) return;
    if (done) announce(said);
    onCopy?.(done);
  };
  return (
    <button {...button} type="button" onClick={() => void press()} className={className}>
      <span className="inline-grid min-w-0 justify-items-center [&>*]:col-start-1 [&>*]:row-start-1">
        {/* Holds the label's width, so that what stands before the button stays where it is. */}
        {copied ? (
          <span
            aria-hidden="true"
            data-words={label}
            className="invisible before:content-[attr(data-words)]"
          />
        ) : null}
        <CrossfadeLabel id={copied ? 'copied' : 'copy'}>
          {copied ? copiedLabel : label}
        </CrossfadeLabel>
      </span>
    </button>
  );
}
