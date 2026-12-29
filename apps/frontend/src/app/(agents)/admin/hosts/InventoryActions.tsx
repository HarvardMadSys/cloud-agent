'use client';

import Link from 'next/link';
import type { RefObject } from 'react';

import { GearIcon } from '@/components/features/settings/icons';
import { Button, buttonClass } from '@/components/ui/Button';
import { PlusIcon } from '@/components/ui/icons';

import { ADD_SERVER_HREF } from '../serverName';
import { CREDENTIALS_SETUP } from './ComputeCredentials';

/** What the list of servers leads to. The page of Add server says what one still needs. */
export function InventoryActions({
  active,
  operationsButton,
  onActivity,
}: {
  /** Operations in progress or waiting for an administrator. */
  active: number;
  operationsButton: RefObject<HTMLButtonElement>;
  onActivity: () => void;
}) {
  return (
    // Wide enough for the count, which is read last: the heading beside it must not wrap again, nor
    // the buttons on a phone, where two of them are short of a word.
    <div
      role="group"
      aria-label="Server inventory actions"
      className="flex min-w-[min(100%,20rem)] flex-wrap items-center gap-2 sm:justify-end"
    >
      <Button ref={operationsButton} onClick={onActivity}>
        Operations
        {active > 0 && <span className="text-xs text-muted">{active} open</span>}
      </Button>
      <Link href={CREDENTIALS_SETUP} prefetch={false} className={buttonClass('secondary')}>
        <GearIcon />
        <span className="max-sm:sr-only">Settings</span>
      </Link>
      <Link href={ADD_SERVER_HREF} className={buttonClass('primary')}>
        <PlusIcon size={16} />
        <span>
          Add <span className="max-sm:sr-only">server</span>
        </span>
      </Link>
    </div>
  );
}
