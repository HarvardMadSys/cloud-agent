'use client';

import { useT } from '@/components/providers';
import { TabStrip } from '@/components/ui/TabStrip';
import { About } from '@/components/ui/About';
import { FormField } from '@/components/ui/FormField';
import { formatFileSize } from '@/lib/metricFormat';

import { useState } from 'react';
import {
  createSkill,
  importGitHubSkill,
  previewSkillImport,
  type SkillApi,
  type SkillImportPreviewApi,
} from '@/lib/api/skills';
import { MAX_SKILL_BYTES } from '@/lib/skillLimits';
import { useAction } from '@/lib/useAction';
import { Refusal } from '@/lib/utils/errors';
import { useSkillLimits } from './useSkillLimits';
import { SkillDialog, SkillErrorMessage, SKILL_BUTTON, SKILL_PRIMARY } from './SkillDialog';
import { SkillDefault } from './SkillDefault';
import { CodeBox } from '@/components/ui/CodeBox';
import '@/lib/i18n/dictionaries/skillLibrary';

const IMPORT_SOURCES = [
  { value: 'github', label: 'skillLibrary.source.github' },
  { value: 'upload', label: 'skillLibrary.upload' },
] as const;

/**
 * Decoded strictly: `file.text()` would turn bytes that are not UTF-8 into U+FFFD and send the
 * skill garbled.
 */
async function skillText(file: File): Promise<string> {
  const bytes = await file.arrayBuffer();
  let content: string;
  try {
    content = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch (cause) {
    // The decoder's own refusal is a TypeError; anything else is some other failure.
    if (cause instanceof TypeError) throw new Refusal('skillLibrary.fileNotText');
    throw cause;
  }
  // NUL is valid UTF-8, but the API refuses any body with one, with a less useful reason.
  if (content.includes('\u0000')) throw new Refusal('skillLibrary.fileNotText');
  return content;
}

export function SkillImportDialog({
  onClose,
  onSaved,
}: {
  onClose: () => void;
  onSaved: (skill: SkillApi) => void;
}) {
  const t = useT();
  const limits = useSkillLimits();
  const [mode, setMode] = useState<'github' | 'upload'>('github');
  const [url, setUrl] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<SkillImportPreviewApi | null>(null);
  const [name, setName] = useState('');
  const [defaultEnabled, setDefaultEnabled] = useState(false);
  const { busy, error, run, clear } = useAction();

  async function review() {
    let input: { url: string } | { content: string };
    if (mode === 'github') {
      if (!url.trim()) throw new Refusal('skillLibrary.urlMissing');
      input = { url: url.trim() };
    } else {
      if (!file) throw new Refusal('skillLibrary.fileMissing');
      // Checked before reading the file; without /config, the API's own cap applies.
      const maxBytes = limits?.max_skill_bytes ?? MAX_SKILL_BYTES;
      if (file.size > maxBytes)
        throw new Error(t('skillLibrary.fileTooLarge', { size: formatFileSize(maxBytes) }));
      input = { content: await skillText(file) };
    }
    const result = await previewSkillImport(input);
    setPreview(result);
    setName(result.name);
  }

  async function confirm(reviewed: SkillImportPreviewApi) {
    const chosen = { name: name.trim(), default_enabled: defaultEnabled };
    if (reviewed.source === 'github' && reviewed.source_url && reviewed.content_digest) {
      const { source_url: url, content_digest } = reviewed;
      return onSaved(await importGitHubSkill({ url, content_digest, ...chosen }));
    }
    const { description, instructions } = reviewed;
    return onSaved(await createSkill({ description, instructions, source: 'uploaded', ...chosen }));
  }

  return (
    <SkillDialog
      title={t(preview ? 'skillLibrary.review' : 'skillLibrary.import')}
      busy={busy}
      onClose={onClose}
      footer={
        <>
          {preview ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setPreview(null);
                clear();
              }}
              className={`${SKILL_BUTTON} mr-auto`}
            >
              {t('skillLibrary.back')}
            </button>
          ) : null}
          <button type="button" disabled={busy} onClick={onClose} className={SKILL_BUTTON}>
            {t('skills.cancel')}
          </button>
          <button
            type="button"
            disabled={!busy && !!preview && !name.trim()}
            aria-disabled={busy}
            aria-busy={busy}
            onClick={() => void run(preview ? () => confirm(preview) : review)}
            className={`${SKILL_PRIMARY} ui-button-held`}
          >
            {t(
              busy
                ? preview
                  ? 'skillLibrary.importing'
                  : 'skillLibrary.reading'
                : preview
                  ? 'skillLibrary.import'
                  : 'skillLibrary.preview',
            )}
          </button>
        </>
      }
    >
      {preview ? (
        <>
          <FormField label={t('skillLibrary.name')}>
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={limits?.max_name_length}
              disabled={busy}
              className="ui-input w-full"
            />
          </FormField>
          <p className="mt-3 whitespace-pre-wrap text-sm text-secondary">{preview.description}</p>
          {preview.source_url ? (
            <a
              href={preview.source_url}
              target="_blank"
              rel="noreferrer"
              className="mt-2 block break-all text-xs text-secondary underline"
            >
              {preview.source_url}
            </a>
          ) : null}
          <div className="mt-5 flex justify-between text-xs text-secondary">
            <span className="inline-flex items-center gap-1">
              SKILL.md
              <About name="SKILL.md">{t('skillLibrary.fileAbout')}</About>
            </span>
            {preview.source_revision ? (
              <span>
                {t('skillLibrary.revision', { revision: preview.source_revision.slice(0, 7) })}
              </span>
            ) : null}
          </div>
          <CodeBox label="SKILL.md" className="mt-2">
            {preview.instructions}
          </CodeBox>
          <SkillDefault checked={defaultEnabled} onChange={setDefaultEnabled} disabled={busy} />
        </>
      ) : (
        <>
          <TabStrip
            kind="pressed"
            label={t('skillLibrary.importSource')}
            items={IMPORT_SOURCES.map(({ value, label }) => ({ value, label: t(label) }))}
            current={mode}
            onChange={(next) => {
              setMode(next);
              clear();
            }}
            disabled={busy}
            className="mb-5"
          />
          {mode === 'github' ? (
            <FormField label={t('skillLibrary.githubUrl')} hint={t('skillLibrary.githubUrlHint')}>
              <input
                type="url"
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                disabled={busy}
                placeholder="https://github.com/your-org/skills/tree/main/code-review"
                className="ui-input w-full"
              />
            </FormField>
          ) : (
            <FormField
              label={t('skillLibrary.file')}
              hint={
                limits
                  ? t('skillLibrary.fileHintUpTo', { size: formatFileSize(limits.max_skill_bytes) })
                  : t('skillLibrary.fileHint')
              }
            >
              <input
                type="file"
                accept=".md,text/markdown,text/plain"
                disabled={busy}
                onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                className="ui-input w-full"
              />
            </FormField>
          )}
        </>
      )}
      <SkillErrorMessage message={error} />
    </SkillDialog>
  );
}
