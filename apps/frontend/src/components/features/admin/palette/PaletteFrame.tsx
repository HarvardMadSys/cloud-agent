'use client';

import {
  useId,
  useLayoutEffect,
  useRef,
  type ComponentPropsWithoutRef,
  type ReactNode,
  type RefObject,
} from 'react';

import { Button } from '@/components/ui/Button';
import { ModalLayer } from '@/components/ui/DialogFrame';
import { SearchIcon } from '@/components/ui/icons';

/** The longest search that the control plane takes. */
const LONGEST = 320;

export interface PaletteFrameProps {
  query: string;
  onQuery: (query: string) => void;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement>;
}

/** The dialog of the console's search, with its field. `children` is what stands under that. */
export function PaletteFrame({
  query,
  onQuery,
  onClose,
  returnFocus,
  standIn,
  isWaiting,
  input,
  children,
}: PaletteFrameProps & {
  /** While the code of the search is downloading. */
  standIn?: boolean;
  /** An Enter is kept until the words are answered. */
  isWaiting?: boolean;
  input?: ComponentPropsWithoutRef<'input'>;
  children: ReactNode;
}) {
  const title = useId();
  const field = useRef<HTMLInputElement>(null);
  // Typing goes on where it was when the search takes the place of its stand-in.
  useLayoutEffect(() => {
    const end = field.current?.value.length ?? 0;
    field.current?.setSelectionRange(end, end);
  }, []);
  return (
    <ModalLayer
      lang="en"
      labelledBy={title}
      onClose={onClose}
      returnFocus={returnFocus}
      initialFocus="input"
      closeOnScrim
      standIn={standIn}
      layerClassName="p-2 sm:pt-[12dvh]"
      className="max-w-[600px] self-start overflow-hidden rounded-2xl border border-border bg-surface-raised text-foreground shadow-card"
    >
      <h2 id={title} className="sr-only">
        Search
      </h2>
      <div className="flex shrink-0 items-center border-b border-border pr-2">
        <label className="flex h-[52px] min-w-0 flex-1 cursor-text items-center gap-3 pl-4">
          <SearchIcon size={16} className="text-muted" />
          <input
            {...input}
            ref={field}
            type="text"
            value={query}
            maxLength={LONGEST}
            onChange={(event) => onQuery(event.target.value)}
            aria-label="Search"
            placeholder="Pages, settings, users, servers"
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            enterKeyHint="go"
            className="h-full min-w-0 flex-1 bg-transparent text-base text-foreground outline-none placeholder:text-muted"
          />
        </label>
        {isWaiting ? (
          <span aria-hidden="true" className="shrink-0 px-2 text-[13px] text-muted">
            Searching…
          </span>
        ) : null}
        {/* For a screen reader without an Escape key, and in view while it has focus. */}
        <Button look="ghost" onClick={onClose} className="sr-only focus:not-sr-only">
          Close
        </Button>
      </div>
      {children}
    </ModalLayer>
  );
}
