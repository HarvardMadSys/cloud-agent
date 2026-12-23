'use client';

// The Overview's first block: one line for each thing that needs an
// administrator, with a link to where it is resolved, or one line saying that
// nothing does. It is the only block on the page that uses colour.

import { StatusText } from '@/components/ui/StatusText';
import Link from 'next/link';

import type { AdminOverview, AdminSecurityChecks } from '@/lib/api/adminOverview';
import { EmptyState } from '@/components/ui/EmptyState';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Section } from '@/components/ui/Section';

import { DETAIL_LINK, FINE_PRINT } from '../console';
import type { ServerSummary } from '../hosts/serverStatus';
import { attentionItems, type AttentionItem } from './attention';
import { type AreaRead } from './OverviewSection';

const HEADING_ID = 'overview-attention';

interface Reads {
  overview: AreaRead<AdminOverview>;
  servers: AreaRead<ServerSummary[]>;
  security: AreaRead<AdminSecurityChecks>;
}

/** What each read is called in the line that says it could not be checked. */
const CHECKED: [keyof Reads, string][] = [
  ['overview', 'applications and failed turns'],
  ['servers', 'servers'],
  ['security', 'security checks'],
];

export function Attention(reads: Reads) {
  const items = attentionItems({
    overview: reads.overview.data,
    servers: reads.servers.data,
    security: reads.security.data,
  });
  const waiting = CHECKED.filter(([key]) => reads[key].data === null && !reads[key].error);
  const unread = CHECKED.filter(([key]) => reads[key].data === null && reads[key].error);
  return (
    <Section id={HEADING_ID} title="Needs attention">
      {items.length > 0 ? (
        <ul>
          {items.map((item) => (
            <Item key={item.key} item={item} />
          ))}
        </ul>
      ) : waiting.length > 0 ? (
        <LoadingLine className="text-sm leading-6">Loading…</LoadingLine>
      ) : unread.length === 0 ? (
        <EmptyState className="text-sm leading-6">Nothing needs attention.</EmptyState>
      ) : null}
      {unread.length > 0 && (
        <p className={`${FINE_PRINT} ${items.length > 0 ? 'mt-2' : ''}`}>
          Not checked, because the read failed: {unread.map(([, name]) => name).join(', ')}. Retry
          is in the section below.
        </p>
      )}
    </Section>
  );
}

function Item({ item }: { item: AttentionItem }) {
  const name = `${item.action}: ${item.area}`;
  const link = `shrink-0 max-sm:pl-3.5 ${DETAIL_LINK}`;
  return (
    <li className="flex flex-wrap items-baseline gap-x-6 gap-y-0.5 border-b border-border/60 py-2.5 text-sm leading-5 last:border-b-0">
      <span className="min-w-0 flex-1 basis-full break-words text-foreground sm:basis-64">
        <StatusText tone={item.tone}>{item.text}</StatusText>
      </span>
      {item.href.startsWith('#') ? (
        <a href={item.href} aria-label={name} className={link}>
          {item.action}
        </a>
      ) : (
        <Link href={item.href} prefetch={false} aria-label={name} className={link}>
          {item.action}
        </Link>
      )}
    </li>
  );
}
