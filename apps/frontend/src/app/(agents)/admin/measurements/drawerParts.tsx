'use client';

import Link from 'next/link';
import type { ReactNode } from 'react';

import { Bone } from '@/components/ui/Bone';
import { CodeBox } from '@/components/ui/CodeBox';
import { Disclosure } from '@/components/ui/Disclosure';

import { ID_LINK } from '../console';

/** A link to the page of what a fact names, 44px high under a finger. */
export function To({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link
      href={href}
      className={`${ID_LINK} [overflow-wrap:anywhere] [@media(pointer:coarse)]:-my-3.5 [@media(pointer:coarse)]:inline-block [@media(pointer:coarse)]:py-3.5`}
    >
      {children}
    </Link>
  );
}

/** All that was recorded, as it came. */
export function RawRecord({ of }: { of: unknown }) {
  return (
    <Disclosure
      summary={
        <>
          <span className="font-medium text-foreground">Raw record</span>
          <span className="ml-auto text-xs text-muted">JSON</span>
        </>
      }
      className="border-y border-border/60"
      summaryClassName="!w-full py-3 text-sm"
      bodyClassName="pb-3"
    >
      <CodeBox label="Raw record">{JSON.stringify(of, null, 2)}</CodeBox>
    </Disclosure>
  );
}

/** Stands for what a drawer still reads. */
export function DrawerOutline({ rows, label }: { rows: number; label: string }) {
  return (
    <>
      <p role="status" className="sr-only">
        {label}
      </p>
      <div aria-hidden="true">
        {Array.from({ length: rows }, (_, row) => (
          <div key={row} className="flex h-10 items-center justify-between gap-6">
            <Bone className="h-2.5 w-32" />
            <Bone className="h-2.5 w-14" />
          </div>
        ))}
      </div>
    </>
  );
}
