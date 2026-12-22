'use client';

import { useCallback, useState } from 'react';

import { PageHeader } from '@/components/ui/PageHeader';
import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE } from '../adminPage';
import { PAGE_STACK } from '../console';
import { Below } from '../outlines';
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
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  // A denied read unmounts the view, and so aborts every other request on the page.
  return denied ? <AdminRequired /> : <DatabaseView onDenied={onDenied} />;
}

function DatabaseView({ onDenied }: { onDenied: () => void }) {
  const backup = useDatabaseBackup(onDenied);
  const pgAdmin = usePgAdmin(onDenied);
  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <PageHeader
          size="admin"
          title="Database"
          description="Inspect stored records and manage database administration tools."
          actions={
            // On a narrow screen the buttons have a row of their own: it is there before they are,
            // and they come together.
            <Below
              ready={!pgAdmin.loading && Boolean(backup.status || backup.error)}
              className="flex min-h-8 flex-wrap items-center gap-2 [@media(pointer:coarse)]:min-h-11"
            >
              <DatabaseBackupButton backup={backup} />
              <PgAdminLink pgAdmin={pgAdmin} />
            </Below>
          }
        />
        <AdminNavigation current="database" />
        <div className={`mt-6 ${PAGE_STACK}`}>
          <DatabaseBackupResult backup={backup} />
          <DatabaseExplorer onDenied={onDenied}>
            <PgAdminNotes pgAdmin={pgAdmin} onDenied={onDenied} />
            <Below ready={!pgAdmin.loading}>
              <DatabaseBackupNotes backup={backup} />
            </Below>
          </DatabaseExplorer>
        </div>
      </section>
    </div>
  );
}
