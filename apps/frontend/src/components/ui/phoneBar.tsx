'use client';

import { createContext, useContext, type ReactNode, type Ref } from 'react';
import { createPortal } from 'react-dom';
import { About } from '@/components/ui/About';
import { Bone } from '@/components/ui/Bone';
import { CrossfadeLabel } from '@/components/ui/CrossfadeLabel';
import { IconButton } from '@/components/ui/IconButton';
import { BackIcon } from '@/components/ui/icons';

// A phone's window has one bar. The shell draws it (`ShellHeader`), with the task list's button and
// the app's name; a page puts its title and its controls in the name's place. What gives way to
// them is in `task-header.css`.

const BarPlace = createContext<HTMLElement | null>(null);

/** The element in the shell's bar that a page fills; null while the bar is not the page's. */
export const PhoneBarPlace = BarPlace.Provider;

/** Puts `children` in the phone's bar. */
export function PhoneBar({ children }: { children: ReactNode }) {
  const place = useContext(BarPlace);
  return place && createPortal(children, place);
}

export interface BarBack {
  /** Says where it goes. */
  label: string;
  onBack: () => void;
}

/** A title over one line, after the way back, which takes the place of the list's button. */
export function BarContent({
  back,
  titleId,
  title,
  line,
  children,
}: {
  back?: BarBack | null;
  /** For a part of the page, whose title takes the focus as it opens. */
  titleId?: string;
  title: ReactNode;
  line: ReactNode;
  children?: ReactNode;
}) {
  return (
    <>
      {back ? (
        <IconButton label={back.label} data-bar-back="" onClick={back.onBack} className="mr-1">
          <BackIcon size={20} />
        </IconButton>
      ) : null}
      <div className="min-w-0 flex-1 px-1">
        <h1
          id={titleId}
          tabIndex={titleId ? -1 : undefined}
          className="flex min-w-0 text-base font-semibold leading-[22px] tracking-tight text-foreground outline-none"
        >
          <CrossfadeLabel id={titleId ?? ''} className="w-full">
            {title}
          </CrossfadeLabel>
        </h1>
        <div className="flex h-[18px] min-w-0 items-center gap-1 whitespace-nowrap text-[13px] leading-[18px] text-secondary">
          {line}
        </div>
      </div>
      {children}
    </>
  );
}

/** The room the list's button takes on the left, so that the title stands in the middle. */
const OPPOSITE = 'flex min-w-[52px] shrink-0 items-center justify-end';

/** A page's title in the middle of the bar, and the page's action at its end. */
export function BarTitle({
  title,
  titleId,
  titleRef,
  about,
  children,
}: {
  title: string;
  titleId?: string;
  /** For a page that gives its heading focus. */
  titleRef?: Ref<HTMLHeadingElement>;
  /** What the (i) beside the title opens. */
  about?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <>
      <div className="flex min-w-0 flex-1 items-center justify-center gap-1">
        <h1
          ref={titleRef}
          id={titleId}
          tabIndex={titleRef ? -1 : undefined}
          className="min-w-0 truncate text-[17px] font-semibold leading-[22px] tracking-tight text-foreground outline-none"
        >
          {title}
        </h1>
        {about ? <About name={title}>{about}</About> : null}
      </div>
      <div className={OPPOSITE}>{children}</div>
    </>
  );
}

/** The bar of such a page before it is drawn. */
export function BarTitleOutline() {
  return (
    <>
      <div aria-hidden="true" className="flex flex-1 justify-center">
        <Bone className="h-4 w-28" />
      </div>
      <div className={OPPOSITE} />
    </>
  );
}

/** The bar before the page knows the task. */
export function BarOutline({ className = '' }: { className?: string }) {
  return (
    <div aria-hidden="true" className={`px-1 ${className}`}>
      <Bone className="h-4 w-40" />
      <Bone className="mt-2 h-2.5 w-24" />
    </div>
  );
}
