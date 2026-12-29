'use client';

import { useState } from 'react';

import { CopyButton } from '@/components/ui/CopyButton';
import { ErrorText } from '@/components/ui/ErrorText';

/**
 * The ID stays selectable for a browser whose clipboard is unavailable (plain HTTP) or refuses it.
 */
export function CopyableId({ value, name }: { value: string; name: string }) {
  const [failed, setFailed] = useState(false);
  return (
    <div className="mt-1 flex flex-wrap items-center gap-x-2 text-xs leading-5">
      <span className="select-all break-all font-mono text-muted">{value}</span>
      <CopyButton
        text={value}
        label="Copy"
        copiedLabel="Copied"
        said={`${name} copied`}
        onCopy={(copied) => setFailed(!copied)}
        aria-label={`Copy ${name}`}
        className="ui-focus-ring -my-1 inline-flex min-h-7 items-center rounded-lg px-1 text-accent hover:underline [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11"
      />
      {failed && (
        <ErrorText as="span" role="alert" className="basis-full">
          Could not copy. Select the ID and copy it.
        </ErrorText>
      )}
    </div>
  );
}
