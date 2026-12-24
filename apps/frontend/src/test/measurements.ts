import type { ProfilingControlRun, ProfilingControlSnapshot } from '@/lib/api/adminMeasurements';

export function controlRun(overrides: Partial<ProfilingControlRun> = {}): ProfilingControlRun {
  return {
    run_id: 'prun-1',
    operations: ['attempt.startup', 'terminal.open'],
    target: { host: 'host-a' },
    expires_at: '2026-09-21T10:10:00Z',
    continuous: false,
    started_at: '2026-09-21T10:00:00Z',
    stopped_at: null,
    stop_reason: null,
    lifecycle: 'pending',
    source: 'admin',
    created_by: 'admin',
    control_revision: 1,
    seconds_remaining: 600,
    ...overrides,
  };
}

export function control(
  overrides: Partial<ProfilingControlSnapshot> = {},
): ProfilingControlSnapshot {
  return {
    deployment: 'default',
    mode: 'admin',
    revision: 3,
    configured: true,
    server_time: '2026-09-21T10:00:00Z',
    status: 'off',
    run: null,
    run_active: false,
    last_stopped_run: null,
    stored_samples: 0,
    budget_scope: 'producer_instance',
    budget_note: 'max_operations is per root producer process, not a deployment-wide cap',
    sync_note:
      'the configuration reaches the control plane, runners and sandbox managers through a background ' +
      'sync; allow up to 30 seconds for a change to take effect everywhere',
    operations: {
      selectable: {
        sandbox_startup: ['attempt.startup'],
        terminal_open: ['terminal.open'],
        file_access: ['files.list', 'files.open'],
      },
      all: ['attempt.startup', 'files.list', 'files.open', 'terminal.open'],
    },
    bounds: { min_duration_seconds: 60, max_duration_seconds: 1800 },
    ...overrides,
  };
}

/** An accepted Start or Stop of `prun-1` that left `snapshot`. */
export function accepted(snapshot: ProfilingControlSnapshot) {
  return { control: snapshot, run_id: 'prun-1', revision: snapshot.revision };
}
