import { useSearchParams } from 'next/navigation';

import { BackLink } from '@/components/ui/BackLink';

import { ADD_SERVER_HREF } from '../../serverName';

const FROM = 'from';
const ADD_SERVER = 'add-server';

/** An address as Add server links to it: the page it opens leads back. */
export function fromAddServer(href: string): string {
  const [page, section] = href.split('#');
  const link = `${page}${page.includes('?') ? '&' : '?'}${FROM}=${ADD_SERVER}`;
  return section === undefined ? link : `${link}#${section}`;
}

/** The way back to Add server, on a page that was opened from there. */
export function useBackToAddServer(): { href: string; label: string } | undefined {
  const from = useSearchParams()?.get(FROM);
  return from === ADD_SERVER ? { href: ADD_SERVER_HREF, label: 'Back to Add server' } : undefined;
}

/** Leads on from a page without losing its way back to Add server, if it has one. */
export function useKeepsWayBack(): (href: string) => string {
  return useBackToAddServer() ? fromAddServer : (href) => href;
}

export function BackToAddServer() {
  const back = useBackToAddServer();
  return back ? <BackLink href={back.href}>{back.label}</BackLink> : null;
}
