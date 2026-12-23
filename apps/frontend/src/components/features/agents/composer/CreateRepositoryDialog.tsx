'use client';

import { DialogFrame } from '@/components/ui/DialogFrame';

import Link from 'next/link';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useT } from '@/components/providers';
import { failure, say, type Message } from '@/lib/i18n/translate';
import {
  createGitHubRepository,
  getAgentConfig,
  listRepoBranches,
  type AgentConfigApi,
  type CreatedGitHubRepository,
} from '@/lib/api/agents';
import { useMountedRef } from '@/lib/useMountedRef';
import { ErrorText } from '@/components/ui/ErrorText';

const FIELD =
  'mt-1 w-full rounded-lg border border-gray-200 bg-transparent px-3 py-2 text-sm text-gray-900 focus:border-focus focus:outline-none focus:ring-1 focus:ring-focus disabled:opacity-60 dark:border-white/10 dark:text-gray-100';
const BUTTON = 'ui-button ui-button-secondary';
const PRIMARY = 'ui-button ui-button-primary';

/** Creation and App access are separate steps; an access retry never creates again. */
export function CreateRepositoryDialog({
  open,
  onClose,
  onAvailable,
}: {
  open: boolean;
  onClose: () => void;
  onAvailable: (repo: string, config: AgentConfigApi) => void;
}) {
  const t = useT();
  const receipt = useRef<HTMLAnchorElement>(null);
  const submission = useRef(false);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [isPrivate, setIsPrivate] = useState(true);
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<CreatedGitHubRepository | null>(null);
  const [error, setError] = useState<Message | null>(null);
  const [checked, setChecked] = useState(false);

  const mounted = useMountedRef();

  useEffect(() => {
    if (open && created) receipt.current?.focus();
  }, [open, created]);

  async function checkAvailability(repository: CreatedGitHubRepository) {
    const config = await getAgentConfig({ fresh: true });
    if (!mounted.current) return;
    if (
      config.github_connected &&
      (repository.accessible || config.repos.includes(repository.repo))
    ) {
      // Config may list an operator allowlist; confirm the App can read the new branch. The
      // creation response's access flag can also age while waiting.
      const branches = await listRepoBranches(repository.repo);
      if (!mounted.current) return;
      if (branches.branches.length > 0) {
        onAvailable(repository.repo, {
          ...config,
          repos: [...new Set([...config.repos, repository.repo])],
        });
        onClose();
        setCreated(null);
        setName('');
        setDescription('');
        setIsPrivate(true);
        setChecked(false);
        return;
      }
    }
    setChecked(true);
  }

  async function create() {
    if (submission.current || created || !name.trim()) return;
    submission.current = true;
    setBusy(true);
    setError(null);
    try {
      const repository = await createGitHubRepository({
        name: name.trim(),
        ...(description.trim() ? { description: description.trim() } : {}),
        private: isPrivate,
      });
      if (!mounted.current) return;
      // Commit success before refreshing: a failed read must not offer another POST.
      setCreated(repository);
      try {
        await checkAvailability(repository);
      } catch (cause: unknown) {
        setError(failure(cause, 'repositoryCreate.refreshFailed'));
      }
    } catch (cause: unknown) {
      setError(failure(cause, 'repositoryCreate.failed'));
    } finally {
      submission.current = false;
      setBusy(false);
    }
  }

  async function refresh() {
    if (!created || submission.current) return;
    submission.current = true;
    setBusy(true);
    setError(null);
    setChecked(false);
    try {
      await checkAvailability(created);
    } catch (cause: unknown) {
      setError(failure(cause, 'repositoryCreate.refreshFailed'));
    } finally {
      submission.current = false;
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void create();
  }

  if (!open) return null;
  const answers = created ? (
    <>
      <Link
        href="/settings/integrations"
        target="_blank"
        rel="noopener noreferrer"
        className={BUTTON}
      >
        {t('composer.repositoryConfigure')}
      </Link>
      <button type="button" onClick={() => void refresh()} disabled={busy} className={PRIMARY}>
        {t(busy ? 'composer.repositoryRefreshing' : 'repositoryCreate.refresh')}
      </button>
    </>
  ) : (
    <>
      <button type="button" onClick={onClose} disabled={busy} className={BUTTON}>
        {t('repositoryCreate.cancel')}
      </button>
      <button type="submit" disabled={busy || !name.trim()} className={PRIMARY}>
        {t(busy ? 'repositoryCreate.creating' : 'repositoryCreate.title')}
      </button>
    </>
  );
  return (
    <DialogFrame
      size="lg"
      title={t(created ? 'repositoryCreate.successTitle' : 'repositoryCreate.title')}
      description={t(created ? 'repositoryCreate.accessNeeded' : 'repositoryCreate.description')}
      closeLabel={t('repositoryCreate.close')}
      onClose={onClose}
      busy={busy}
      initialFocus="input"
      onSubmit={created ? undefined : submit}
      footer={answers}
    >
      {created ? (
        <>
          <a
            ref={receipt}
            href={created.web_url}
            target="_blank"
            rel="noopener noreferrer"
            className="break-all text-sm font-medium ui-link"
          >
            {created.repo}
          </a>
          {checked ? (
            <p role="status" className="mt-3 text-sm text-secondary">
              {t('repositoryCreate.notAvailable')}
            </p>
          ) : null}
        </>
      ) : (
        <div className="space-y-4">
          <label className="block text-sm font-medium text-gray-700 dark:text-gray-200">
            {t('repositoryCreate.name')}
            <input
              name="name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              required
              maxLength={100}
              pattern="[A-Za-z0-9][A-Za-z0-9_.-]*"
              autoComplete="off"
              disabled={busy}
              className={FIELD}
            />
          </label>
          <label className="block text-sm font-medium text-gray-700 dark:text-gray-200">
            {t('repositoryCreate.repositoryDescription')}
            <textarea
              name="description"
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              maxLength={350}
              rows={2}
              disabled={busy}
              className={FIELD}
            />
          </label>
          <fieldset disabled={busy} className="space-y-2 text-sm text-gray-700 dark:text-gray-200">
            <legend className="mb-2 font-medium">{t('repositoryCreate.visibility')}</legend>
            <label className="flex items-start gap-2">
              <input
                type="radio"
                name="visibility"
                checked={isPrivate}
                onChange={() => setIsPrivate(true)}
                className="mt-1"
              />
              <span>
                {t('repositoryCreate.private')}
                <span className="block text-xs text-secondary">
                  {t('repositoryCreate.privateDescription')}
                </span>
              </span>
            </label>
            <label className="flex items-start gap-2">
              <input
                type="radio"
                name="visibility"
                checked={!isPrivate}
                onChange={() => setIsPrivate(false)}
                className="mt-1"
              />
              <span>
                {t('repositoryCreate.public')}
                <span className="block text-xs text-secondary">
                  {t('repositoryCreate.publicDescription')}
                </span>
              </span>
            </label>
          </fieldset>
          <p className="text-xs text-secondary">{t('repositoryCreate.readme')}</p>
        </div>
      )}
      {error ? (
        <ErrorText role="alert" className="mt-4 text-sm">
          {say(t, error)}
        </ErrorText>
      ) : null}
    </DialogFrame>
  );
}
