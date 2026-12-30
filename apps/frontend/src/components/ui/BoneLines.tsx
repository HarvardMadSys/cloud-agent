import type { ReactNode } from 'react';

import { Bone } from './Bone';

const LINES = ['w-full', 'w-full', 'w-2/3'];

/**
 * Words that are not to be read yet, as grey bars in the lines that they take: a text that waits
 * for a name in it, or the one that stood here last time. The text around it is `leading-5`.
 */
export function BoneLines({ children }: { children: ReactNode }) {
  return (
    <span className="relative inline-block max-w-full align-bottom">
      <span className="invisible">{children}</span>
      <span aria-hidden="true" className="absolute inset-0 flex flex-col overflow-hidden">
        {LINES.map((width, line) => (
          <span key={line} className="flex h-5 shrink-0 items-center">
            <Bone className={`h-2.5 ${width}`} />
          </span>
        ))}
      </span>
    </span>
  );
}
