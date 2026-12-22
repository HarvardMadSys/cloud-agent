'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../AdminPageHeader';
import { HEAD_ACTIONS, PAGE_HEAD, PAGE_STACK } from '../console';
import { AdminRequired } from '../shared';
import {
  DatabaseBackupButton,
  DatabaseBackupNotes,
  DatabaseBackupResult,
  useDatabaseBackup,
} from './DatabaseBackup';
import { DatabaseExplorer } from './DatabaseExplorer';
import { PgAdminLink, PgAdminNotes, usePgAdmin } from './PgAdminTools';

export default function AdminDatabasePage() {
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) return <AdminRequired />;
  return <DatabaseView key={state.user?.id ?? 'admin'} />;
}

function DatabaseView() {
  const [denied, setDenied] = useState(false);
  const requests = useRef(new Set<AbortController>());
  const trackRequest = useCallback((controller: AbortController) => {
    requests.current.add(controller);
    return () => requests.current.delete(controller);
  }, []);
  const onDenied = useCallback(() => {
    for (const controller of requests.current) controller.abort();
    setDenied(true);
  }, []);

  useEffect(() => {
    const active = requests.current;
    return () => {
      for (const controller of active) controller.abort();
    };
  }, []);

  const backup = useDatabaseBackup({ trackRequest, onDenied });
  const pgAdmin = usePgAdmin({ trackRequest, onDenied });

  if (denied) return <AdminRequired />;

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <div className={PAGE_HEAD}>
          <AdminPageHeader
            section="Database"
            description="Inspect stored records and manage database administration tools."
          />
          <div className={HEAD_ACTIONS}>
            <DatabaseBackupButton backup={backup} />
            <PgAdminLink pgAdmin={pgAdmin} />
          </div>
        </div>
        <AdminNavigation current="database" />
        <div className={`mt-6 ${PAGE_STACK}`}>
          <DatabaseBackupResult backup={backup} />
          <DatabaseExplorer trackRequest={trackRequest} onDenied={onDenied} />
          <PgAdminNotes pgAdmin={pgAdmin} trackRequest={trackRequest} onDenied={onDenied} />
          <DatabaseBackupNotes backup={backup} />
        </div>
      </section>
    </div>
  );
}
