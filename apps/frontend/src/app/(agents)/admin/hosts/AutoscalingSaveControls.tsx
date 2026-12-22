import { ReviewFooter } from '../settings/ReviewedEditing';
import { buttonClass, ErrorNotice } from './compute-ui';

/**
 * The form's error, conflict and saved notices, the revision, and while
 * editing, Cancel and Review changes.
 */
export default function AutoscalingSaveControls({
  revision,
  error,
  conflict,
  saved,
  editing,
  changed,
  busy,
  enabled,
  saveBlockers,
  enableBlockers,
  onCancel,
  onReview,
  load,
}: {
  revision: number;
  error: string | null;
  conflict: boolean;
  saved: boolean;
  editing: boolean;
  /** How many settings the draft changes. */
  changed: number;
  busy: boolean;
  /** Whether the draft turns the pool on, which `enableBlockers` then forbids. */
  enabled: boolean;
  saveBlockers: string[];
  enableBlockers: string[];
  onCancel: () => void;
  onReview: (button: HTMLButtonElement) => void;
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
      <p className="text-xs text-secondary">Revision {revision}</p>
      {editing && (
        <ReviewFooter
          subject="Auto-scaling"
          changed={changed}
          busy={busy}
          canReview={!saveBlockers.length && !(enabled && enableBlockers.length)}
          onCancel={onCancel}
          onReview={onReview}
          className="border-t border-border pt-4"
        />
      )}
    </>
  );
}
