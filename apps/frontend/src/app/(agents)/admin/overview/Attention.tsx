'use client';

import Link from 'next/link';

import { Bone } from '@/components/ui/Bone';
import { buttonClass } from '@/components/ui/Button';
import { CheckIcon } from '@/components/ui/icons';
import { Section } from '@/components/ui/Section';
import { StatusText } from '@/components/ui/StatusText';
import { Tooltip } from '@/components/ui/Tooltip';

import type { AttentionItem } from './attentionItem';

const ROW =
  'flex min-h-[3.0625rem] items-center gap-3 border-b border-border/60 py-2 text-sm leading-5 max-sm:items-start';
const SIZE = 'shrink-0 px-2.5 py-0 [@media(pointer:fine)]:min-h-7';
const BUTTON = `${buttonClass('secondary', 'sm')} ${SIZE}`;

/**
 * What waits for an administrator, one line each, and the button that leads to it, if it has one.
 * `items` is null while nothing is known; `unsure` says that some of it could not be read.
 */
export function Attention({ items, unsure }: { items: AttentionItem[] | null; unsure: boolean }) {
  return (
    <Section title="Needs attention">
      {items === null ? (
        <LoadingRows rows={3} />
      ) : items.length > 0 ? (
        <ul className="-mt-2">
          {items.map((item) => (
            <Item key={item.key} item={item} />
          ))}
        </ul>
      ) : unsure ? (
        <p className="-mt-2 py-3.5 text-sm leading-5 text-secondary">
          Not everything could be checked
        </p>
      ) : (
        <p className="-mt-2 flex min-h-[3.0625rem] items-center gap-2 text-sm leading-5 text-secondary">
          <CheckIcon className="h-4 w-4 text-status-success" />
          Nothing needs attention
        </p>
      )}
    </Section>
  );
}

function LoadingRows({ rows }: { rows: number }) {
  return (
    <div className="-mt-2">
      {Array.from({ length: rows }, (_, row) => (
        <div key={row} className={ROW}>
          <Bone className="h-2.5 w-56 max-w-full" />
        </div>
      ))}
    </div>
  );
}

function Item({ item }: { item: AttentionItem }) {
  return (
    <li className={ROW}>
      {/* The dot is level with the first line, however many there are. */}
      <StatusText
        // People who wait for approval wait for the reader, so they are amber.
        tone={item.tone === 'info' ? 'warning' : item.tone}
        className="min-w-0 flex-1 [&>:first-child]:mt-[7px] [&>:first-child]:self-start"
      >
        <span title={item.hint} className="min-w-0 break-words text-foreground">
          {item.text}
          {item.detail ? (
            <span className="ml-2 text-muted max-sm:ml-0 max-sm:block">{item.detail}</span>
          ) : null}
        </span>
      </StatusText>
      {item.href !== undefined && <Lead item={item} />}
    </li>
  );
}

function Lead({ item }: { item: Extract<AttentionItem, { href: string }> }) {
  const name = [item.action, item.text, item.opens].filter(Boolean).join(': ');
  const link = item.external ? (
    <a
      href={item.href}
      target="_blank"
      rel="noopener noreferrer"
      hrefLang="en"
      aria-label={name}
      className={BUTTON}
    >
      {item.action}
    </a>
  ) : (
    <Link href={item.href} prefetch={false} aria-label={name} className={BUTTON}>
      {item.action}
    </Link>
  );
  // Neither the keyboard nor a screen reader comes to the words of the line.
  return item.hint ? <Tooltip content={item.hint.replaceAll('\n', ' · ')}>{link}</Tooltip> : link;
}
