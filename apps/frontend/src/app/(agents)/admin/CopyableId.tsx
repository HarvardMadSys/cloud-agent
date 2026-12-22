'use client';

import { useEffect, useRef, useState } from 'react';

import { useMountedRef } from '@/lib/useMountedRef';

/** Copies `value`; what the write says after the component unmounted is dropped. */
export function useCopy(value: string) {
  const [copied, setCopied] = useState<boolean | 'failed'>(false);
  const reset = useRef<number | undefined>(undefined);
  const mounted = useMountedRef();
  useEffect(() => () => window.clearTimeout(reset.current), []);
  const copy = async () => {
    window.clearTimeout(reset.current);
    try {
      await navigator.clipboard.writeText(value);
      if (!mounted.current) return;
      setCopied(true);
      reset.current = window.setTimeout(() => setCopied(false), 1500);
    } catch {
      if (mounted.current) setCopied('failed');
    }
  };
  return { copied, copy };
}

/**
 * The ID stays selectable for a browser whose clipboard is unavailable (plain HTTP) or refuses it.
 */
export function CopyableId({ value, name }: { value: string; name: string }) {
  const { copied, copy } = useCopy(value);
  return (
    <div className="mt-1 flex flex-wrap items-center gap-x-2 text-xs leading-5">
      <span className="select-all break-all font-mono text-muted">{value}</span>
      <button
        type="button"
        aria-label={`Copy ${name}`}
        className="ui-focus-ring -my-1 inline-flex min-h-7 items-center rounded-lg px-1 text-accent hover:underline [@media(pointer:coarse)]:min-h-11"
        onClick={() => void copy()}
      >
        {copied === true ? 'Copied' : 'Copy'}
      </button>
      <span role="status" className="sr-only">
        {copied === true ? `${name} copied` : ''}
      </span>
      {copied === 'failed' && (
        <span role="alert" className="basis-full text-status-error">
          Could not copy. Select the ID and copy it.
        </span>
      )}
    </div>
  );
}
