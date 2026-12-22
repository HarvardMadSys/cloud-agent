'use client';

import { CrossfadeLabel } from '@/components/ui/CrossfadeLabel';
import { useCopy } from '@/components/ui/CopyFeedback';

/**
 * An ID under a page's heading, with a button that copies it. The ID stays
 * selectable for a browser that has no clipboard here (a page served over
 * plain HTTP) or refuses it.
 */
export function CopyableId({ value, name }: { value: string; name: string }) {
  const { state, copy } = useCopy();
  return (
    <div className="mt-1 flex flex-wrap items-center gap-x-2 text-xs leading-5">
      <span className="select-all break-all font-mono text-muted">{value}</span>
      <button
        type="button"
        aria-label={`Copy ${name}`}
        className="ui-focus-ring -my-1 inline-flex min-h-7 items-center rounded-lg px-1 text-accent hover:underline [@media(pointer:coarse)]:min-h-11"
        onClick={() => void copy(value)}
      >
        <CrossfadeLabel id={state === 'copied' ? 'copied' : 'copy'}>
          {state === 'copied' ? 'Copied' : 'Copy'}
        </CrossfadeLabel>
      </button>
      <span role="status" className="sr-only">
        {state === 'copied' ? `${name} copied` : ''}
      </span>
      {state === 'failed' && (
        <span role="alert" className="basis-full text-status-error">
          Could not copy. Select the ID and copy it.
        </span>
      )}
    </div>
  );
}
