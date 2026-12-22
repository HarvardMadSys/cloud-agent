'use client';
// Composing mail to accounts, adapted from HybridInference's broadcast email
// tab: a ready-made message or a subject with a Markdown body, the account
// states and application states it goes to, a preview with the recipient
// count, a test to yourself, and sending now or at a chosen time. As upstream,
// a preview belongs to the exact message and audience it showed: any change
// asks for a new one, and sending is confirmed with the recipient count.
import { useState } from 'react';
import { Select } from '@/components/ui/Select';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import type { WaitlistStatus } from '@/lib/api/accounts';
import {
  createMail,
  previewMail,
  testMail,
  type AccountStatus,
  type MailMessage,
  type MailPreview,
} from '@/lib/api/accountAdmin';
import { say, type Message, type TranslationKey } from '@/lib/i18n/translate';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { Section } from '@/components/ui/Section';
import { dateTime } from '../../shared';
import { FORM_ACTIONS, FORM_LABEL, FORM_ROW, Notice } from '../../console';
import { FILTERS, STATES, stateLabel } from '../options';

// A closed account (stored as `deleted`) is never mailed, so it is no audience.
const STATUSES: AccountStatus[] = ['active', 'suspended'];
const ADMISSIONS: WaitlistStatus[] = ['approved', 'pending', 'not_applied', 'rejected', 'revoked'];
// Each template's values, and the label its field shows.
const TEMPLATE_FIELDS: Record<
  'maintenance' | 'announcement',
  { field: string; label: TranslationKey }[]
> = {
  maintenance: [
    { field: 'date', label: 'adminAccounts.mail.field.date' },
    { field: 'duration', label: 'adminAccounts.mail.field.duration' },
  ],
  announcement: [
    { field: 'feature_name', label: 'adminAccounts.mail.field.featureName' },
    { field: 'description', label: 'adminAccounts.mail.field.description' },
  ],
};

function toggle<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

/** The start of the current minute: the earliest time Send at can name. */
function thisMinute(): Date {
  const now = new Date();
  now.setSeconds(0, 0);
  return now;
}

/** `date` as a `datetime-local` value, in this browser's time zone. */
function localMinute(date: Date): string {
  const pad = (part: number) => String(part).padStart(2, '0');
  const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  return `${day}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** How long ago Send at may be when the message is created: the server's grace. */
const SCHEDULE_GRACE_MS = 60_000;

/** Whether the server would refuse `scheduledAt` now as already past (`scheduled_in_past`). */
function hasPassed(scheduledAt: Date | null): boolean {
  return scheduledAt !== null && scheduledAt.getTime() < Date.now() - SCHEDULE_GRACE_MS;
}

/**
 * The latest Send at, in this browser's time zone. The server reads a year of
 * four digits, and a time past the year 9999 in UTC goes out in
 * `toISOString`'s six-digit form (`+010000-…Z`). A day before the end of that
 * year, this one is still within it in UTC from any time zone.
 */
const LATEST = '9999-12-30T00:00';

/** Whether `scheduledAt` is later than `LATEST`, which the server may not be able to read. */
function isTooLate(scheduledAt: Date | null): boolean {
  // A year past 9999, which a picker may take, may not parse at all (NaN): refused too.
  return scheduledAt !== null && !(scheduledAt.getTime() <= new Date(LATEST).getTime());
}

// Send at's own refusals, which choosing another time answers. Send at knows
// them as these objects, not by their words, which change with the language.
const WHEN_PAST: Message = { key: 'adminAccounts.mail.whenPast' };
const WHEN_LATE: Message = { key: 'adminAccounts.mail.whenLate' };

/** What a request on its way does: show a preview, or send the message or a test of it. */
type RequestKind = 'preview' | 'send';

function Choices<T extends string>({
  legend,
  all,
  labelOf,
  chosen,
  onChange,
  disabled,
}: {
  legend: string;
  all: T[];
  /** A state's label: the one the account list's filter shows for it. */
  labelOf: (value: T) => string;
  chosen: T[];
  onChange: (value: T[]) => void;
  disabled: boolean;
}) {
  return (
    // The legend floats, which makes it a cell of the row's grid like any label.
    <fieldset className={`min-w-0 ${FORM_ROW}`} disabled={disabled}>
      <legend className={`float-left ${FORM_LABEL} sm:!pt-0`}>{legend}</legend>
      <div className="flex flex-wrap gap-x-5 gap-y-2 text-sm leading-5 text-foreground">
        {all.map((value) => (
          <label key={value} className="flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={chosen.includes(value)}
              onChange={() => onChange(toggle(chosen, value))}
            />
            {labelOf(value)}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function MessageFields({
  message,
  onMessage,
  disabled,
}: {
  message: MailMessage;
  onMessage: (change: Partial<MailMessage>) => void;
  /** While the message or a test of it is sent: an edit then would not be what is sent. */
  disabled: boolean;
}) {
  const t = useT();
  const template = message.template_key;
  return (
    <>
      <div className={FORM_ROW}>
        <label className={FORM_LABEL} htmlFor="mail-template">
          {t('adminAccounts.mail.message')}
        </label>
        <div className="min-w-0 space-y-2">
          <Select
            id="mail-template"
            disabled={disabled}
            value={template ?? ''}
            onValueChange={(value) =>
              onMessage({
                template_key: (value || null) as MailMessage['template_key'],
                template_vars: {},
              })
            }
            options={[
              { value: '', label: t('adminAccounts.mail.custom') },
              { value: 'maintenance', label: t('adminAccounts.mail.maintenance') },
              { value: 'announcement', label: t('adminAccounts.mail.announcement') },
            ]}
          />
          {template ? (
            TEMPLATE_FIELDS[template].map(({ field, label }) => (
              <input
                key={field}
                className="ui-input w-full"
                aria-label={t(label)}
                placeholder={t(label)}
                value={message.template_vars[field] ?? ''}
                disabled={disabled}
                onChange={(e) =>
                  onMessage({
                    template_vars: { ...message.template_vars, [field]: e.target.value },
                  })
                }
              />
            ))
          ) : (
            <>
              <input
                className="ui-input w-full"
                aria-label={t('adminAccounts.mail.subject')}
                placeholder={t('adminAccounts.mail.subject')}
                maxLength={300}
                value={message.subject}
                disabled={disabled}
                onChange={(e) => onMessage({ subject: e.target.value })}
              />
              <textarea
                className="ui-input w-full font-mono"
                aria-label={t('adminAccounts.mail.body')}
                placeholder={t('adminAccounts.mail.bodyPlaceholder')}
                rows={8}
                maxLength={100000}
                value={message.body_markdown}
                disabled={disabled}
                onChange={(e) => onMessage({ body_markdown: e.target.value })}
              />
            </>
          )}
        </div>
      </div>
      <Choices
        legend={t('adminAccounts.mail.accountState')}
        all={STATUSES}
        labelOf={(value) => stateLabel(STATES, value, t)}
        chosen={message.target_statuses}
        onChange={(target_statuses) => onMessage({ target_statuses })}
        disabled={disabled}
      />
      <Choices
        legend={t('adminAccounts.mail.applicationState')}
        all={ADMISSIONS}
        labelOf={(value) => stateLabel(FILTERS, value, t)}
        chosen={message.target_admissions}
        onChange={(target_admissions) => onMessage({ target_admissions })}
        disabled={disabled}
      />
    </>
  );
}

function SendConfirmation({
  count,
  scheduledAt,
  busy,
  onConfirm,
  onBack,
}: {
  count: number;
  scheduledAt: Date | null;
  busy: boolean;
  onConfirm: () => void;
  onBack: () => void;
}) {
  const { locale, t } = useLocale();
  // In the administrator's language, as the question around it is.
  const when = scheduledAt ? dateTime(scheduledAt.toISOString(), { locale }) : undefined;
  const one = count === 1;
  const schedule = one
    ? 'adminAccounts.mail.confirmScheduleTextOne'
    : 'adminAccounts.mail.confirmScheduleText';
  const send = one ? 'adminAccounts.mail.confirmSendTextOne' : 'adminAccounts.mail.confirmSendText';
  const question = when ? t(schedule, { count, when }) : t(send, { count });
  // The button says what it does, to how many accounts.
  const scheduleButton = one
    ? 'adminAccounts.mail.scheduleForOne'
    : 'adminAccounts.mail.scheduleFor';
  const sendButton = one ? 'adminAccounts.mail.sendToOne' : 'adminAccounts.mail.sendTo';
  return (
    <div className="space-y-3 border-t border-border/60 py-3.5" role="alertdialog">
      <p className="text-sm text-foreground">{question}</p>
      <div className="flex flex-wrap gap-2">
        <button className="ui-button ui-button-primary" disabled={busy} onClick={onConfirm}>
          {t(scheduledAt ? scheduleButton : sendButton, { count })}
        </button>
        <button className="ui-button ui-button-secondary" disabled={busy} onClick={onBack}>
          {t('adminAccounts.mail.back')}
        </button>
      </div>
    </div>
  );
}

function PreviewPanel({ preview }: { preview: MailPreview }) {
  const t = useT();
  return (
    <div className="space-y-2 border-t border-border/60 pt-3.5">
      <p className="text-sm text-foreground">
        {t(
          preview.recipient_count === 1
            ? 'adminAccounts.mail.recipientsOne'
            : 'adminAccounts.mail.recipients',
          { count: preview.recipient_count, subject: preview.subject },
        )}
      </p>
      {preview.delivery_problem && <Notice error>{preview.delivery_problem}</Notice>}
      <iframe
        title={t('adminAccounts.mail.previewFrame')}
        sandbox=""
        className="h-64 w-full rounded border border-border bg-surface"
        srcDoc={preview.html}
      />
    </div>
  );
}

function ComposerActions({
  busy,
  ready,
  sendable,
  canMail,
  scheduled,
  onPreview,
  onTest,
  onSend,
}: {
  busy: boolean;
  ready: boolean;
  sendable: boolean;
  /** False while the current preview reports a problem: a send or a test would be refused. */
  canMail: boolean;
  scheduled: boolean;
  onPreview: () => void;
  onTest: () => void;
  onSend: () => void;
}) {
  const t = useT();
  return (
    <div className={`${FORM_ACTIONS} border-t border-border/60 pb-3.5 pt-3.5`}>
      <button
        className="ui-button ui-button-secondary"
        disabled={busy || !ready}
        onClick={onPreview}
      >
        {t('adminAccounts.mail.preview')}
      </button>
      <button
        className="ui-button ui-button-secondary"
        disabled={busy || !ready || !canMail}
        onClick={onTest}
      >
        {t('adminAccounts.mail.test')}
      </button>
      <button
        className="ui-button ui-button-primary"
        disabled={busy || !sendable || !canMail}
        onClick={onSend}
      >
        {scheduled ? t('adminAccounts.mail.schedule') : t('adminAccounts.mail.send')}
      </button>
    </div>
  );
}

const EMPTY: MailMessage = {
  template_key: null,
  template_vars: {},
  subject: '',
  body_markdown: '',
  target_statuses: ['active'],
  target_admissions: ['approved'],
};

export function MailComposer({ onSent }: { onSent: () => void }) {
  const t = useT();
  const [message, setMessage] = useState<MailMessage>(EMPTY);
  const [when, setWhen] = useState('');
  // A preview, and the exact message and audience it showed.
  const [shown, setShown] = useState<{ preview: MailPreview; key: string } | null>(null);
  const [confirming, setConfirming] = useState(false);
  // Said in the language on screen as they are shown, not when they are set.
  const [error, setError] = useState<Message | null>(null);
  const [notice, setNotice] = useState<Message | null>(null);
  // The request on its way, if any. Every action waits for it, and the fields
  // wait while the message or a test of it is sent: an edit then would not be
  // what is sent. An edit during a preview only makes that preview stale.
  const [pending, setPending] = useState<RequestKind | null>(null);
  const busy = pending !== null;
  const sending = pending === 'send';
  // Send at has passed: say so in place of a confirmation the server would refuse.
  const refusePast = () => {
    setConfirming(false);
    setError(WHEN_PAST);
  };
  async function run(kind: RequestKind, action: () => Promise<Message | null>) {
    setPending(kind);
    setError(null);
    setNotice(null);
    try {
      setNotice(await action());
    } catch (cause) {
      if (cause instanceof APIError && cause.code === 'scheduled_in_past') refusePast();
      else setError({ text: getErrorMessage(cause) });
    } finally {
      setPending(null);
    }
  }
  const ready = message.target_statuses.length > 0 && message.target_admissions.length > 0;
  const key = JSON.stringify(message);
  const current = shown?.key === key ? shown.preview : null;
  const sendable = ready && current !== null && !current.delivery_problem;
  // The preview says why the server would refuse this message, a missing mail
  // transport included: then the test, which it would refuse too, is off.
  const canMail = !current?.delivery_problem;
  const scheduledAt = when ? new Date(when) : null;
  return (
    <Section id="mail-new" title={t('adminAccounts.mail.new')}>
      <MessageFields
        message={message}
        onMessage={(change) => setMessage((previous) => ({ ...previous, ...change }))}
        disabled={sending}
      />
      <div className={FORM_ROW}>
        <label className={FORM_LABEL} htmlFor="mail-when">
          {t('adminAccounts.mail.when')}
        </label>
        <div>
          <input
            id="mail-when"
            className="ui-input"
            type="datetime-local"
            min={localMinute(thisMinute())}
            max={LATEST}
            value={when}
            // Held while the message or a test of it is sent: a time changed then
            // would close the confirmation, while the message goes ahead at the
            // time it was sent.
            disabled={sending}
            onChange={(e) => {
              setWhen(e.target.value);
              // A new time is confirmed afresh, and answers "That time has passed"
              // or "later than the server can store".
              setConfirming(false);
              setError((previous) =>
                previous === WHEN_PAST || previous === WHEN_LATE ? null : previous,
              );
            }}
          />
        </div>
      </div>
      {error && (
        <div className="pb-3">
          <Notice error>{say(t, error)}</Notice>
        </div>
      )}
      {notice && (
        <div className="pb-3">
          <Notice>{say(t, notice)}</Notice>
        </div>
      )}
      <ComposerActions
        busy={busy}
        ready={ready}
        sendable={sendable && !confirming}
        canMail={canMail}
        scheduled={Boolean(when)}
        onPreview={() =>
          void run('preview', async () => {
            setShown({ preview: await previewMail(message), key });
            setConfirming(false);
            return null;
          })
        }
        onTest={() =>
          void run('send', async () => {
            await testMail(message);
            return { key: 'adminAccounts.mail.testSent' };
          })
        }
        onSend={() => {
          // A time already past would go at the next pass, not when the
          // confirmation says, and the server may not read one past LATEST.
          const refusal = hasPassed(scheduledAt)
            ? WHEN_PAST
            : isTooLate(scheduledAt)
              ? WHEN_LATE
              : null;
          setError(refusal);
          setConfirming(refusal === null);
        }}
      />
      {shown && !current && <Notice>{t('adminAccounts.mail.stale')}</Notice>}
      {current && confirming && (
        <SendConfirmation
          count={current.recipient_count}
          scheduledAt={scheduledAt}
          busy={busy}
          onBack={() => setConfirming(false)}
          onConfirm={() => {
            // The server measures Send at when the message is created, so the
            // time spent confirming counts.
            if (hasPassed(scheduledAt)) return refusePast();
            void run('send', async () => {
              const created = await createMail(message, scheduledAt?.toISOString() ?? null);
              setConfirming(false);
              setShown(null);
              onSent();
              const count = created.recipient_count;
              const key =
                count === 1 ? 'adminAccounts.mail.queuedOne' : 'adminAccounts.mail.queued';
              return { key, vars: { count } };
            });
          }}
        />
      )}
      {current && <PreviewPanel preview={current} />}
    </Section>
  );
}
