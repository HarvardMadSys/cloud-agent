'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { getErrorMessage } from '@/lib/utils/errors';

import { useEffect, useState } from 'react';
import { useT } from '@/components/providers';
import { say } from '@/lib/i18n/translate';
import {
  deleteSkill,
  getSkill,
  updateSkill,
  type SkillApi,
  type SkillSummaryApi,
} from '@/lib/api/skills';
import {
  SkillDefault,
  SkillDialog,
  SkillErrorMessage,
  SKILL_BUSY,
  SKILL_BUTTON,
} from './SkillDialog';
import { SkillEditor } from './SkillEditor';
import { SkillImportDialog } from './SkillImportDialog';
import { useSkillLibrary } from './useSkillLibrary';
import { SkillRow, SOURCE_LABELS, type SkillAction } from './SkillRow';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/features/settings/layout';

const ROW_BUTTON = 'min-h-8 [@media(pointer:coarse)]:min-h-11';

function SkillDetails({
  summary,
  action = 'view',
  onSaved,
  onClose,
  onEdit,
  onChanged,
  onRemoved,
}: {
  summary: SkillSummaryApi;
  action?: SkillAction;
  onSaved: (skill: SkillApi) => void;
  onClose: () => void;
  onEdit: (skill: SkillApi) => void;
  onChanged: (skill: SkillApi) => void;
  onRemoved: (id: number) => void;
}) {
  const [skill, setSkill] = useState<SkillApi | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(action === 'remove');
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let current = true;
    setLoading(true);
    setError(null);
    getSkill(summary.id)
      .then((result) => {
        if (current) setSkill(result);
      })
      .catch((cause) => {
        if (current) setError(getErrorMessage(cause));
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
    };
  }, [summary.id, retry]);

  async function changeDefault(value: boolean) {
    if (!skill || busy) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await updateSkill(skill.id, {
        revision: skill.revision,
        default_enabled: value,
      });
      setSkill(updated);
      onChanged(updated);
    } catch (cause) {
      setError(getErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!skill || busy) return;
    setBusy(true);
    setError(null);
    try {
      await deleteSkill(skill.id, skill.revision);
      onRemoved(skill.id);
    } catch (cause) {
      setError(getErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  }

  if (skill && action === 'edit') {
    return <SkillEditor skill={skill} onClose={onClose} onSaved={onSaved} />;
  }

  return (
    <SkillDialog
      title={skill?.name ?? summary.name}
      description={skill?.description ?? summary.description}
      busy={busy}
      onClose={onClose}
      footer={
        skill && !loading ? (
          removing ? (
            <>
              <p className="w-full pb-2 text-sm leading-6 text-secondary">
                Remove this skill from your library? Existing conversations keep their saved
                version.
              </p>
              <button
                type="button"
                disabled={busy}
                onClick={() => setRemoving(false)}
                className={`${SKILL_BUTTON} ui-focus-ring min-h-11`}
              >
                Cancel
              </button>
              <button
                type="button"
                aria-disabled={busy}
                onClick={() => void remove()}
                className={`ui-button min-h-11 bg-red-600 text-white hover:bg-red-700 dark:bg-red-500 dark:hover:bg-red-600 ${SKILL_BUSY}`}
              >
                {busy ? 'Removing…' : 'Confirm removal'}
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                disabled={busy}
                onClick={() => setRemoving(true)}
                className="ui-button mr-auto min-h-11 text-status-error hover:bg-red-50 disabled:opacity-50 dark:hover:bg-red-500/10"
              >
                Remove skill
              </button>
              {skill.source !== 'github' ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onEdit(skill)}
                  className={`${SKILL_BUTTON} ui-focus-ring min-h-11`}
                >
                  Edit skill
                </button>
              ) : null}
              <button
                type="button"
                disabled={busy}
                onClick={onClose}
                className="ui-button ui-button-primary min-h-11"
              >
                Done
              </button>
            </>
          )
        ) : undefined
      }
    >
      {loading ? (
        <p role="status" className="text-sm text-muted">
          Loading skill…
        </p>
      ) : skill ? (
        <>
          <div className="flex flex-wrap items-center gap-2 text-xs text-secondary">
            <span>{SOURCE_LABELS[skill.source]}</span>
            <span>· Version {skill.content_revision ?? skill.revision}</span>
            {skill.source_revision ? <span>· {skill.source_revision.slice(0, 7)}</span> : null}
          </div>
          {skill.source_url ? (
            <a
              href={skill.source_url}
              target="_blank"
              rel="noreferrer"
              className="ui-focus-ring mt-2 block break-all rounded text-xs ui-link"
            >
              {skill.source_url}
            </a>
          ) : null}
          <h3 className="mt-5 text-sm font-medium text-foreground">Instructions</h3>
          <pre className="mt-2 max-h-80 overflow-y-auto whitespace-pre-wrap break-words rounded-xl border border-border bg-surface-muted p-4 text-xs leading-relaxed text-foreground">
            {skill.instructions}
          </pre>
          <SkillDefault
            checked={skill.default_enabled}
            onChange={(value) => void changeDefault(value)}
            disabled={removing}
            busy={busy}
          />
        </>
      ) : null}
      <SkillErrorMessage message={error} />
      {error ? (
        <button
          type="button"
          onClick={() => {
            setRemoving(false);
            setRetry((value) => value + 1);
          }}
          disabled={busy}
          className={`${SKILL_BUTTON} ui-focus-ring mt-3 min-h-11`}
        >
          Refresh skill
        </button>
      ) : null}
    </SkillDialog>
  );
}

type DialogState =
  | { kind: 'create'; skill?: SkillApi }
  | { kind: 'import' }
  | { kind: 'detail'; skill: SkillSummaryApi; action?: SkillAction }
  | null;

/** Personal instruction library, directly below MCP on the Integrations page. */
/** "Skills", and how many there are once the list is read. */
function SkillsTitle({ count, read }: { count: number; read: boolean }) {
  return read && count ? (
    <>
      Skills <span className="tabular-nums">· {count}</span>
    </>
  ) : (
    <>Skills</>
  );
}

export function SkillsSection() {
  const t = useT();
  const { skills, setSkills, loading, error, reload } = useSkillLibrary();
  const [dialog, setDialog] = useState<DialogState>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  function changed(skill: SkillApi) {
    setSkills((rows) =>
      [...rows.filter((row) => row.id !== skill.id), skill].sort((a, b) =>
        a.name.localeCompare(b.name),
      ),
    );
  }
  function saved(skill: SkillApi) {
    changed(skill);
    setDialog(null);
    setMutationError(null);
    setNotice(`${skill.name} saved to your skills.`);
  }
  async function toggle(skill: SkillSummaryApi) {
    if (busyId !== null) return;
    setBusyId(skill.id);
    setMutationError(null);
    setNotice(null);
    try {
      changed(
        await updateSkill(skill.id, {
          revision: skill.revision,
          default_enabled: !skill.default_enabled,
        }),
      );
      setNotice('Defaults updated for new tasks.');
    } catch (cause) {
      setMutationError(getErrorMessage(cause));
      void reload();
    } finally {
      setBusyId(null);
    }
  }

  const listError = mutationError ?? (error && say(t, error));
  return (
    <div lang="en">
      <SettingsSection
        id="skills-heading"
        title={<SkillsTitle count={skills.length} read={!loading && !error} />}
        description="Save reusable instructions for your agents."
        action={
          <>
            <button
              type="button"
              onClick={() => setDialog({ kind: 'import' })}
              disabled={loading}
              className={`ui-button ui-button-ghost ${ROW_BUTTON}`}
            >
              Import skill
            </button>
            <button
              type="button"
              onClick={() => setDialog({ kind: 'create' })}
              disabled={loading}
              className={`ui-button ui-button-secondary ${ROW_BUTTON}`}
            >
              Create skill
            </button>
          </>
        }
      >
        {notice ? (
          <p role="status" className="mt-3 break-words text-[13px] leading-5 text-foreground/80">
            {notice}
          </p>
        ) : null}
        {listError || error ? (
          <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] leading-5">
            {listError ? (
              <ErrorText role="alert" className="min-w-0 break-words">
                {listError}
              </ErrorText>
            ) : null}
            {error ? (
              <button
                type="button"
                onClick={() => void reload()}
                className={`ui-button ui-button-ghost ${ROW_BUTTON}`}
              >
                Try again
              </button>
            ) : null}
          </div>
        ) : null}
        {loading ? (
          <SettingsGroup>
            <SettingsRow description={<span role="status">Loading skills…</span>} />
          </SettingsGroup>
        ) : !error && skills.length ? (
          <SettingsGroup as="ul">
            {skills.map((skill) => (
              <SkillRow
                key={skill.id}
                skill={skill}
                busy={busyId !== null}
                onToggle={() => void toggle(skill)}
                onAction={(action) => setDialog({ kind: 'detail', skill, action })}
              />
            ))}
          </SettingsGroup>
        ) : !error ? (
          <SettingsGroup>
            <SettingsRow
              description={
                <>
                  <span className="block">Your workflows, ready to reuse</span>
                  <span className="block">Import a skill or create your own instructions.</span>
                </>
              }
            />
          </SettingsGroup>
        ) : null}
      </SettingsSection>
      {dialog?.kind === 'create' ? (
        <SkillEditor skill={dialog.skill} onClose={() => setDialog(null)} onSaved={saved} />
      ) : null}
      {dialog?.kind === 'import' ? (
        <SkillImportDialog onClose={() => setDialog(null)} onSaved={saved} />
      ) : null}
      {dialog?.kind === 'detail' ? (
        <SkillDetails
          summary={dialog.skill}
          action={dialog.action}
          onSaved={saved}
          onClose={() => setDialog(null)}
          onEdit={(skill) => setDialog({ kind: 'create', skill })}
          onChanged={changed}
          onRemoved={(id) => {
            setSkills((rows) => rows.filter((row) => row.id !== id));
            setDialog(null);
            setNotice('Skill removed from your library.');
          }}
        />
      ) : null}
    </div>
  );
}
