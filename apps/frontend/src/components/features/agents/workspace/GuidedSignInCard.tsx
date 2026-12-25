'use client';

import { useEffect, useMemo, useState } from 'react';
import { useT } from '@/components/providers';
import { CopyButton } from '@/components/ui/CopyButton';
import { ErrorText } from '@/components/ui/ErrorText';
import { Spinner } from '@/components/ui/Spinner';
import { parseCliSignInOutput, signInFlowKind } from './parseCliSignInOutput';

export type GuidedSignInStatus = 'starting' | 'waiting' | 'completing' | 'done' | 'failed';

interface GuidedSignInCardProps {
  runtime: string;
  agent: string;
  account: string;
  kept?: boolean;
  status: GuidedSignInStatus;
  rawOutput: string;
  error?: string | null;
  /** Send a pasted authorization code directly to the sign-in PTY stdin. */
  onSubmitCode?: (code: string) => Promise<void> | void;
  onRetry?: () => void;
  /** Whether to show the collapsible verbatim CLI output block. */
  showRawToggle?: boolean;
}

function DeviceCodePanel({
  runtime,
  account,
  url,
  code,
}: {
  runtime: string;
  account: string;
  url: string | null;
  code: string | null;
}) {
  const t = useT();
  const [copyNote, setCopyNote] = useState(false);

  async function copyAndOpen() {
    if (code && typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(code);
        setCopyNote(true);
        setTimeout(() => setCopyNote(false), 2500);
      } catch {
        // Clipboard access can be denied; still open the verification link.
      }
    }
    if (url) {
      window.open(url, '_blank', 'noopener,noreferrer');
    }
  }

  return (
    <div className="space-y-3 rounded-xl border border-border bg-surface-muted/30 p-4">
      {code ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-surface px-3.5 py-2.5">
          <div className="min-w-0">
            <p className="text-[11px] font-medium uppercase tracking-wide text-muted">
              {t('subscription.guidedCodeLabel')}
            </p>
            <p
              data-testid="guided-device-code"
              className="mt-0.5 select-all font-mono text-lg font-semibold tracking-widest text-foreground"
            >
              {code}
            </p>
          </div>
          <CopyButton
            text={code}
            label={t('subscription.guidedCopy')}
            copiedLabel={t('subscription.guidedCopied')}
            className="ui-button ui-button-secondary h-8 px-2.5 text-xs"
          />
        </div>
      ) : null}

      {url ? (
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void copyAndOpen()}
            className="ui-button ui-button-primary text-[13px]"
          >
            {code
              ? t('subscription.guidedCopyAndOpen', { account })
              : t('subscription.guidedOpen', { account })}
          </button>
          {copyNote ? (
            <span role="status" className="text-xs text-secondary">
              {t('subscription.guidedCodeCopied')}
            </span>
          ) : null}
        </div>
      ) : null}

      {runtime === 'codex' ? (
        <p className="text-xs leading-5 text-secondary">
          {t('subscription.guidedCodexDeviceAuthNote')}
        </p>
      ) : null}

      <div className="flex items-center gap-2 text-xs text-secondary">
        <Spinner size="sm" />
        <span>{t('subscription.guidedWaiting', { account })}</span>
      </div>
    </div>
  );
}

function PasteCodePanel({
  runtime,
  account,
  url,
  onSubmitCode,
}: {
  runtime: string;
  account: string;
  url: string | null;
  onSubmitCode?: (code: string) => Promise<void> | void;
}) {
  const t = useT();
  const [pastedCode, setPastedCode] = useState('');
  const [submittingCode, setSubmittingCode] = useState(false);

  async function submitPastedCode(event: React.FormEvent) {
    event.preventDefault();
    const trimmed = pastedCode.trim();
    if (!trimmed || !onSubmitCode || submittingCode) return;
    setSubmittingCode(true);
    try {
      await onSubmitCode(trimmed);
      setPastedCode('');
    } finally {
      setSubmittingCode(false);
    }
  }

  return (
    <div className="space-y-3 rounded-xl border border-border bg-surface-muted/30 p-4">
      {url ? (
        <div className="space-y-1.5">
          <p className="text-xs font-medium text-secondary">
            {t('subscription.guidedStepOpen', { account })}
          </p>
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className="ui-button ui-button-primary inline-flex text-[13px]"
          >
            {t('subscription.guidedOpen', { account })}
          </a>
        </div>
      ) : null}

      {onSubmitCode ? (
        <form onSubmit={(event) => void submitPastedCode(event)} className="space-y-1.5">
          <label
            htmlFor={`guided-code-${runtime}`}
            className="block text-xs font-medium text-secondary"
          >
            {t('subscription.guidedStepPaste', { account })}
          </label>
          <div className="flex gap-2">
            <input
              id={`guided-code-${runtime}`}
              type="text"
              value={pastedCode}
              onChange={(event) => setPastedCode(event.target.value)}
              placeholder={t('subscription.guidedPastePlaceholder')}
              autoComplete="off"
              spellCheck={false}
              className="ui-input h-9 min-w-0 flex-1 font-mono text-xs"
            />
            <button
              type="submit"
              disabled={!pastedCode.trim() || submittingCode}
              className="ui-button ui-button-secondary h-9 shrink-0 px-3 text-xs"
            >
              {submittingCode ? t('subscription.guidedSubmitting') : t('subscription.guidedSubmit')}
            </button>
          </div>
        </form>
      ) : null}
    </div>
  );
}

function RawTerminalDrawer({
  cleanText,
  open,
  onToggle,
}: {
  cleanText: string;
  open: boolean;
  onToggle: () => void;
}) {
  const t = useT();
  if (!cleanText.trim()) return null;
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="text-xs font-medium text-secondary hover:text-foreground"
      >
        {t(open ? 'subscription.guidedHideTerminal' : 'subscription.guidedShowTerminal')}
      </button>
      {open ? (
        <pre className="mt-2 max-h-44 overflow-auto whitespace-pre-wrap break-all rounded-lg border border-border bg-surface-muted/60 p-3 font-mono text-[11px] leading-4 text-secondary">
          {cleanText}
        </pre>
      ) : null}
    </div>
  );
}

/**
 * Structured sign-in guidance layered over an unmodified vendor CLI PTY stream:
 * - Device-code runtimes (Grok Build, Codex, Muse Code): code pill + copy-and-open link.
 * - Paste-code runtimes (Claude Code, Antigravity): open link + native paste-code input.
 */
export function GuidedSignInCard({
  runtime,
  agent,
  account,
  kept = false,
  status,
  rawOutput,
  error,
  onSubmitCode,
  onRetry,
  showRawToggle = true,
}: GuidedSignInCardProps) {
  const t = useT();
  const flow = signInFlowKind(runtime);
  const parsed = useMemo(() => parseCliSignInOutput(runtime, rawOutput), [runtime, rawOutput]);
  const [rawOpen, setRawOpen] = useState(false);

  useEffect(() => {
    if (status === 'failed') {
      setRawOpen(true);
      return;
    }
    if (parsed.url || status !== 'waiting' || !parsed.cleanText.trim()) return;
    const timer = setTimeout(() => setRawOpen(true), 4000);
    return () => clearTimeout(timer);
  }, [parsed.url, parsed.cleanText, status]);

  if (status === 'done') {
    return (
      <div
        role="status"
        className="flex items-center gap-2.5 rounded-xl border border-emerald-500/30 bg-emerald-500/5 px-4 py-3 text-sm text-foreground"
      >
        <span
          aria-hidden="true"
          className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-500/15 text-xs font-semibold text-emerald-700 dark:text-emerald-300"
        >
          ✓
        </span>
        <span className="font-medium">{t('subscription.guidedDone', { account })}</span>
      </div>
    );
  }

  const waitingForPrompt =
    status === 'starting' || (status === 'waiting' && !parsed.url && !parsed.code);
  const showInteractive = status === 'waiting' && Boolean(parsed.url || parsed.code);

  return (
    <div className="space-y-3">
      {waitingForPrompt ? (
        <div
          role="status"
          className="flex items-center gap-2.5 rounded-xl border border-border bg-surface-muted/40 px-4 py-3 text-[13px] text-secondary"
        >
          <Spinner size="sm" />
          <span>{t('subscription.guidedStarting', { agent })}</span>
        </div>
      ) : null}

      {status === 'completing' ? (
        <div
          role="status"
          className="flex items-center gap-2.5 rounded-xl border border-border bg-surface-muted/40 px-4 py-3 text-[13px] text-secondary"
        >
          <Spinner size="sm" />
          <span>{t('subscription.guidedSaving', { account })}</span>
        </div>
      ) : null}

      {showInteractive ? (
        flow === 'device-code' ? (
          <DeviceCodePanel
            runtime={runtime}
            account={account}
            url={parsed.url}
            code={parsed.code}
          />
        ) : (
          <PasteCodePanel
            runtime={runtime}
            account={account}
            url={parsed.url}
            onSubmitCode={onSubmitCode}
          />
        )
      ) : null}

      <p className="text-xs leading-5 text-secondary">
        {t(kept ? 'subscription.signInHintKept' : 'subscription.signInHint', { agent, account })}
      </p>

      {error ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <ErrorText role="alert" className="text-xs leading-5">
            {error}
          </ErrorText>
          {onRetry ? (
            <button
              type="button"
              onClick={onRetry}
              className="ui-button ui-button-secondary h-8 px-2.5 text-xs"
            >
              {t('common.retry')}
            </button>
          ) : null}
        </div>
      ) : null}

      {showRawToggle ? (
        <RawTerminalDrawer
          cleanText={parsed.cleanText}
          open={rawOpen}
          onToggle={() => setRawOpen((open) => !open)}
        />
      ) : null}
    </div>
  );
}
