'use client';

import type { ReactNode, Ref } from 'react';

import { DocumentTitle } from '@/components/ui/DocumentTitle';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';

import { AdminPage } from '../../AdminPage';
import { ReadNotice } from '../../ReadNotice';
import { useBackToAddServer } from '../../servers/add/fromAddServer';
import { AdminRequired } from '../../shared';
import type { useAdminRead } from '../../useAdminRead';
import { subjectHref } from '../subjects';

const SERVERS = { href: subjectHref('servers'), label: 'Servers settings' };

/** A page behind the settings of the servers. */
export function ServerSettingsPage({
  title,
  titleRef,
  about,
  actions,
  state,
  back = SERVERS,
  denied,
  read,
  children,
}: {
  title: string;
  titleRef?: Ref<HTMLHeadingElement>;
  about?: ReactNode;
  actions?: ReactNode;
  /** Under the title. */
  state?: ReactNode;
  back?: { href: string; label: string };
  denied: boolean;
  /** What the page shows. Its first failure is the list's to say, a later one stands above it. */
  read?: Pick<ReturnType<typeof useAdminRead<unknown>>, 'data' | 'error' | 'stale' | 'retry'>;
  children: ReactNode;
}) {
  const { href, label } = useBackToAddServer() ?? back;
  if (denied) return <AdminRequired />;
  return (
    <AdminPage section="settings">
      <DocumentTitle title={`${title} · Admin`} />
      <PageHeader
        back={<BackLink href={href}>{label}</BackLink>}
        title={title}
        titleRef={titleRef}
        about={about}
        actions={actions}
      >
        {state ? <div className="mt-1 text-sm">{state}</div> : null}
      </PageHeader>
      {read?.data ? (
        <ReadNotice error={read.error} stale={read.stale} onRetry={read.retry} />
      ) : null}
      {children}
    </AdminPage>
  );
}
