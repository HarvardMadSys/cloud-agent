import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { timeTitle } from '../shared';

/** The sandbox's newest incident within a day, so a sandbox in trouble stands out. */
export function SandboxIncidentBadge({ sandbox }: { sandbox: AdminSandbox }) {
  if (!sandbox.last_incident) return null;
  const kind = sandbox.last_incident.replace(/[._]+/g, ' ');
  return (
    <span
      className="block truncate text-xs text-status-error"
      title={timeTitle(sandbox.last_incident_at)}
    >
      Incident: {kind}
    </span>
  );
}
