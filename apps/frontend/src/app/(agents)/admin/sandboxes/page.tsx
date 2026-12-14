'use client';

import { Suspense, useCallback, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';

import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../AdminPageHeader';
import { useQueryFilters } from '../users/filters';
import { queryFromSandboxFilters, sandboxFiltersFromQuery } from './filters';
import { SandboxResults } from './SandboxResults';

function AdminRequired() {
  return (
    <div lang="en" className="flex flex-1 flex-col items-center justify-center gap-3 p-8">
      <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">
        Admin access required
      </h1>
      <p className="text-sm text-gray-500 dark:text-gray-400">
        Sandboxes across users are visible to admins only.
      </p>
    </div>
  );
}

export default function AdminSandboxesPage() {
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) return <AdminRequired />;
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
  if (denied) return <AdminRequired />;
  return (
    <div lang="en" className="min-w-0 flex-1">
      <section className={ADMIN_PAGE}>
        <AdminPageHeader
          section="Sandboxes"
          description="Inspect retained environments, workload, and resource usage across servers."
        />
        <AdminNavigation current="sandboxes" />
        <SandboxResults onDenied={onDenied} filters={filters} onFiltersChange={setFilters} />
      </section>
    </div>
  );
}
