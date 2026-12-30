'use client';

import { useCallback, useState } from 'react';

import { PageHeader } from '@/components/ui/PageHeader';
import { AdminPage } from '../AdminPage';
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

const DATABASE_ABOUT = (
  <>
    <p>Queries only read, and leave out sensitive content and credentials.</p>
    <p>
      A backup holds every account, conversation and setting: keep it as safe as the database
      itself. Saved secrets stay encrypted under the settings root key, which it does not include.
      Restore it with pg_restore 17 or newer. Each download is recorded in the audit log.
    </p>
    <p>
      pgAdmin asks for your pgAdmin account, and its database connections for your PostgreSQL
      credentials.
    </p>
  </>
);

function DatabaseView({ onDenied }: { onDenied: () => void }) {
  const backup = useDatabaseBackup(onDenied);
  const pgAdmin = usePgAdmin(onDenied);
  const answered = pgAdmin.answered && backup.answered;
  const noButton = answered && !backup.offered && !pgAdmin.offered;
  return (
    <AdminPage section="database">
      <PageHeader
        title="Database"
        about={DATABASE_ABOUT}
        actions={
          // On a narrow screen the buttons have a row of their own: it is there before they are,
          // and they come together. It goes where there turns out to be none.
          noButton ? null : (
            <Below
              ready={answered}
              className="flex min-h-8 flex-wrap items-center gap-2 [@media(pointer:coarse)]:min-h-11"
            >
              <DatabaseBackupButton backup={backup} />
              <PgAdminLink pgAdmin={pgAdmin} />
            </Below>
          )
        }
      />
      <DatabaseBackupResult backup={backup} />
      <DatabaseExplorer onDenied={onDenied}>
        <PgAdminNotes pgAdmin={pgAdmin} onDenied={onDenied} />
        <Below ready={!pgAdmin.loading}>
          <DatabaseBackupNotes backup={backup} />
        </Below>
      </DatabaseExplorer>
    </AdminPage>
  );
}
