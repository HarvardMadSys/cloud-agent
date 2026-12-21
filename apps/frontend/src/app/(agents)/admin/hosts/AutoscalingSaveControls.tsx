import type { CloudLabAutoscalingPolicy } from '@/lib/api/compute';

import { buttonClass, ErrorNotice, primaryClass } from './compute-ui';

/** The form's error, conflict and saved notices, and its save button with the revision. */
export default function AutoscalingSaveControls({
  policy,
  error,
  conflict,
  saved,
  saving,
  dirty,
  saveBlockers,
  enableBlockers,
  load,
}: {
  policy: CloudLabAutoscalingPolicy;
  error: string | null;
  conflict: boolean;
  saved: boolean;
  saving: boolean;
  dirty: boolean;
  saveBlockers: string[];
  enableBlockers: string[];
  load: (replaceDraft: boolean) => Promise<void>;
}) {
  return (
    <>
      <ErrorNotice error={error} />
      {conflict && (
        <div className="rounded-xl border border-status-warning/20 bg-status-warning/5 p-4 text-sm">
          <p>
            Your draft is preserved. Refresh from the server to discard it and load the latest
            revision.
          </p>
          <button className={`${buttonClass} mt-3`} type="button" onClick={() => void load(true)}>
            Refresh from server
          </button>
        </div>
      )}
      {saved && (
        <p role="status" className="text-sm text-status-success">
          Auto-scaling settings saved.
        </p>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <button
          className={primaryClass}
          type="submit"
          disabled={
            saving ||
            !dirty ||
            saveBlockers.length > 0 ||
            (policy.enabled && enableBlockers.length > 0)
          }
        >
          {saving ? 'Saving…' : 'Save auto-scaling'}
        </button>
        <span className="text-xs text-muted">Revision {policy.revision}</span>
      </div>
    </>
  );
}
