'use client';

import { Suspense, useCallback, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { PageHeader } from '@/components/ui/PageHeader';

import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE } from '../adminPage';
import { AdminRequired } from '../shared';
import { useQueryFilters } from '../users/filters';
import { queryFromSandboxFilters, sandboxFiltersFromQuery } from './filters';
import { SandboxResults } from './SandboxResults';

const ADMINS_ONLY = 'Sandboxes across users are visible to admins only.';

export default function AdminSandboxesPage() {
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin'))
    return <AdminRequired message={ADMINS_ONLY} />;
  return (
    <Suspense fallback={null}>
      <SandboxesView key={state.user?.id ?? 'admin'} />
    </Suspense>
  );
}

function SandboxesView() {
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  // In the address bar, so Back from a sandbox, a reload or a link shows the same list.
  const [filters, setFilters] = useQueryFilters(sandboxFiltersFromQuery, queryFromSandboxFilters);
  if (denied) return <AdminRequired message={ADMINS_ONLY} />;
  return (
    <div lang="en" className="min-w-0 flex-1">
      <section className={ADMIN_PAGE}>
        <SandboxResults
          onDenied={onDenied}
          filters={filters}
          onFiltersChange={setFilters}
          head={(actions) => (
            <PageHeader
              size="admin"
              title="Sandboxes"
              description="Inspect retained environments, workload, and resource usage across servers."
              actions={actions}
            />
          )}
          notices={<AdminNavigation current="sandboxes" />}
        />
      </section>
    </div>
  );
}
