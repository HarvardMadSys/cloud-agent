import type { ButtonHTMLAttributes, ReactNode, Ref } from 'react';
import { ForwardIcon } from './icons';

/** The card that a sheet's rows stand on, on the `cards` ground of a `DialogFrame`. */
export const SHEET_CARD = 'overflow-hidden rounded-2xl bg-surface dark:bg-surface-hover';

/** A sheet's rows that belong together. */
export function SheetGroup({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <div role={label ? 'group' : undefined} aria-label={label} className={`mt-3 ${SHEET_CARD}`}>
      {children}
    </div>
  );
}

/** One thing to do or to open, with the value it has now. */
export function SheetRow({
  icon,
  label,
  detail,
  note,
  opens = false,
  danger = false,
  rowRef,
  ...button
}: {
  icon?: ReactNode;
  label: string;
  detail?: ReactNode;
  /** Why it cannot be used, under its name. */
  note?: string;
  /** Shows something else in the sheet's place, or over it. */
  opens?: boolean;
  /** Red: it takes something away. */
  danger?: boolean;
  rowRef?: Ref<HTMLButtonElement>;
} & Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'className' | 'type'>) {
  return (
    <button
      ref={rowRef}
      type="button"
      className={`group/row flex w-full items-stretch gap-3 pl-3.5 text-left text-base leading-6 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus disabled:opacity-50 aria-disabled:opacity-50 ${danger ? 'text-status-error' : 'text-foreground'}`}
      {...button}
    >
      {icon ? (
        <span
          className={`flex w-5 shrink-0 items-center justify-center [&_svg]:h-5 [&_svg]:w-5 ${danger ? '' : 'text-secondary'}`}
        >
          {icon}
        </span>
      ) : null}
      <span className="flex min-h-12 min-w-0 flex-1 items-center gap-2 border-t border-border py-1.5 pr-3.5 group-first/row:border-transparent">
        <span className={note ? 'min-w-0' : detail === undefined ? 'min-w-0 truncate' : 'shrink-0'}>
          {label}
          {note ? <span className="block text-[13px] leading-[18px]">{note}</span> : null}
        </span>
        {detail === undefined ? null : (
          <span className="ml-auto min-w-0 truncate text-[15px] text-secondary">{detail}</span>
        )}
        {opens ? (
          <ForwardIcon
            size={16}
            className={`shrink-0 text-muted ${detail === undefined ? 'ml-auto' : ''}`}
          />
        ) : null}
      </span>
    </button>
  );
}
