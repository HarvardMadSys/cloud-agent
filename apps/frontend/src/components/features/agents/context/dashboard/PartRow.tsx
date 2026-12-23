'use client';

// One line of the browser's table: a part or an item, its change, its size and its share, in the
// same columns on every line. The line under it is as long as its share of the largest one.

import type { ReactNode } from 'react';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { Disclosing } from '@/components/ui/Disclosing';

/** The table's columns: its mark, its name, then the three numbers. */
export const COLUMNS =
  'grid grid-cols-[2rem_minmax(0,1fr)_3.5rem_3.25rem_2.5rem] items-center gap-x-2';
const NUMBER = 'text-right tabular-nums';

export function PartRow({
  part,
  glideKey,
  bg,
  name,
  detail,
  change,
  tokens,
  share,
  length,
  title,
  action,
  open,
  onToggle,
  children,
}: {
  /** The category it stands for, which the bar and the trend share. */
  part: string;
  glideKey: string;
  /** Its colour; null for one that nothing measured. */
  bg: string | null;
  name: ReactNode;
  /** A quieter word after the name: how many items it holds. */
  detail?: ReactNode;
  change?: ReactNode;
  tokens: ReactNode;
  share?: string;
  /** Its size over the largest one's, 0 to 1. */
  length: number;
  title?: string;
  /** A control of the row's own, under its name. */
  action?: ReactNode;
  open: boolean;
  /** Absent where the row has nothing to open. */
  onToggle?: () => void;
  children?: ReactNode;
}) {
  const cells = (
    <>
      <span aria-hidden="true" className="flex items-center gap-1.5">
        <DisclosureChevron open={open} className={onToggle ? 'text-muted' : 'invisible'} />
        <span
          className={`h-2 w-2 shrink-0 rounded-sm ${bg ?? 'border border-dashed border-muted'}`}
        />
      </span>
      <span className="truncate">
        <span className={bg ? 'text-foreground' : 'text-secondary'}>{name}</span>
        {detail ? <span className="ml-2 tabular-nums text-muted">{detail}</span> : null}
      </span>
      <span className={`${NUMBER} text-secondary`}>{change}</span>
      {share === undefined ? (
        <span className="col-span-2 whitespace-nowrap text-right text-muted">{tokens}</span>
      ) : (
        <>
          <span className={`${NUMBER} text-foreground`}>{tokens}</span>
          <span className={`${NUMBER} text-secondary`}>{share}</span>
        </>
      )}
    </>
  );
  const line = `${COLUMNS} min-h-9 w-full px-2 text-left text-[13px]`;
  return (
    <Disclosing as="li" open={open} title={title} data-glide-row={glideKey} className="-mx-2">
      {onToggle ? (
        <button
          type="button"
          data-part-row={part}
          aria-expanded={open}
          onClick={onToggle}
          className={`ui-focus-ring rounded-md hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11 ${line}`}
        >
          {cells}
        </button>
      ) : (
        <div data-part-row={part} className={`rounded-md ${line}`}>
          {cells}
        </div>
      )}
      {action ? <div className="-mt-1 pb-1.5 pl-12 text-[12px]">{action}</div> : null}
      <span aria-hidden="true" className="mx-2 block h-px overflow-hidden bg-border">
        <span
          className={`block h-full origin-left transition-transform duration-smooth ease-spring-smooth ${bg ?? ''}`}
          style={{ transform: `scaleX(${Math.max(0, Math.min(1, length))})` }}
        />
      </span>
      {open ? (
        <div data-disclosure-body="" className="pb-4 pl-12 pr-2 pt-2.5 text-[13px]">
          {children}
        </div>
      ) : null}
    </Disclosing>
  );
}
