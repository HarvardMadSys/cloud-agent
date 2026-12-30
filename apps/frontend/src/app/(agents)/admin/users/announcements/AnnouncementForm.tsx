'use client';
// Writing an announcement: a ready-made message or one's own, who gets it, and when. The mail
// beside it follows the typing. What is sent is always the exact message the server has just shown,
// to a number of people it has just counted, and only once that number was agreed to. The draft
// stays while the page is left, and so does the word that an attempt may have gone.
import Link from 'next/link';
import { useId, useRef, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';
import { dateTime } from '@/components/features/admin/dates';
import { FIELD_LABEL, FIELD_LAYOUT, FormField } from '@/components/ui/FormField';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { Section } from '@/components/ui/Section';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { useConfirm } from '@/components/ui/useConfirm';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import {
  createMail,
  previewMail,
  testMail,
  type AudienceCount,
  type MailEntry,
  type MailMessage,
  type MailPreview,
} from '@/lib/api/accountAdmin';
import type { TranslationKey } from '@/lib/i18n/translate';
import { leaving, useAction } from '@/lib/useAction';
import { APIError, Refusal, getErrorMessage } from '@/lib/utils/errors';
import { useAdminView } from '../../adminKept';
import { mailPeople } from '../../reads/users';
import { useAdminRead } from '../../useAdminRead';
import { DETAIL_COLUMN, DETAIL_LINK, Notice } from '../../console';
import { ADMISSIONS, STATUSES } from './describe';
import { MailFrame } from './MailFrame';
import {
  LATEST_MINUTE,
  TEMPLATE_FIELDS,
  WHEN_LATE,
  WHEN_PAST,
  earliestMinute,
  isComplete,
  messageOf,
  previewable,
  refusalOf,
  type Draft,
  type Kind,
} from './message';
import { useDraft, type Doubt, type Written } from './useDraft';
import { useMailPreview } from './useMailPreview';

const KINDS: { value: Kind; label: TranslationKey }[] = [
  { value: 'maintenance', label: 'adminAccounts.mail.maintenance' },
  { value: 'announcement', label: 'adminAccounts.mail.announcement' },
  { value: 'custom', label: 'adminAccounts.mail.custom' },
];
const TIMES: { value: 'now' | 'at'; label: TranslationKey }[] = [
  { value: 'now', label: 'adminAccounts.mail.now' },
  { value: 'at', label: 'adminAccounts.mail.at' },
];

/** People come and go while a message is written: at Send there may be nobody left. */
const NOBODY_NOW = new Refusal('adminAccounts.mail.nobodyNow');
const ALREADY_GONE = new Refusal('adminAccounts.mail.otherGone');
const WAS_CANCELLED = new Refusal('adminAccounts.mail.wasCancelled');

/** What is said of earlier attempts. */
const DOUBTS: Record<NonNullable<Doubt>, TranslationKey> = {
  repeatable: 'adminAccounts.mail.doubtRepeatable',
  unsure: 'adminAccounts.mail.doubt',
  gone: 'adminAccounts.mail.gone',
};

function toggle<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

/** A row of the form whose control is several, or names itself. */
function GroupRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={`${FIELD_LAYOUT.setting} items-center`}>
      <span className={FIELD_LABEL}>{label}</span>
      {children}
    </div>
  );
}

function Choices<T extends string>({
  legend,
  options,
  chosen,
  onToggle,
  disabled,
  countOf,
}: {
  legend: string;
  options: { value: T; label: TranslationKey }[];
  chosen: T[];
  onToggle: (value: T) => void;
  disabled: boolean;
  /** How many people each brings; without it nothing is said of them. */
  countOf?: (value: T) => number;
}) {
  const t = useT();
  const counted = useCounted();
  const id = useId();
  return (
    // The legend floats, which makes it a cell of the row's grid like any label.
    <fieldset className={`min-w-0 ${FIELD_LAYOUT.setting}`} disabled={disabled}>
      <legend className={`float-left pt-1.5 ${FIELD_LABEL}`}>{legend}</legend>
      <div className="flex flex-col text-sm leading-5 text-foreground">
        {options.map(({ value, label }) => (
          <div key={value} className="flex items-center gap-2.5">
            <label className="flex min-h-8 grow items-center gap-2.5 [@media(pointer:coarse)]:min-h-11">
              <input
                type="checkbox"
                className="h-4 w-4 shrink-0"
                checked={chosen.includes(value)}
                aria-describedby={countOf && `${id}-${value}`}
                onChange={() => onToggle(value)}
              />
              {t(label)}
            </label>
            {countOf && (
              <span className="tabular-nums text-muted">
                {countOf(value)}
                <span id={`${id}-${value}`} hidden>
                  {counted(
                    'adminAccounts.mail.peopleOne',
                    'adminAccounts.mail.peopleCount',
                    countOf(value),
                  )}
                </span>
              </span>
            )}
          </div>
        ))}
      </div>
    </fieldset>
  );
}

interface PartProps {
  draft: Draft;
  /** From the draft as it is by then: two fields may change before the page is drawn again. */
  onChange: (change: (draft: Draft) => Partial<Draft>) => void;
  /** From the press on Send, or on the test, until it is over: an edit would not be sent. */
  disabled: boolean;
}

function MessageRows({ draft, onChange, disabled }: PartProps) {
  const t = useT();
  const { kind } = draft;
  return (
    <Section id="mail-message" title={t('adminAccounts.mail.message')}>
      <GroupRow label={t('adminAccounts.mail.startFrom')}>
        <SegmentedControl
          kind="radio"
          name="mail-kind"
          layout="wrap"
          label={t('adminAccounts.mail.startFrom')}
          items={KINDS.map(({ value, label }) => ({ value, label: t(label) }))}
          value={kind}
          held={disabled}
          onChange={(next) => onChange(() => ({ kind: next }))}
        />
      </GroupRow>
      {kind === 'custom' ? (
        <>
          <FormField layout="setting" label={t('adminAccounts.mail.subject')}>
            <input
              className="ui-input w-full"
              maxLength={300}
              value={draft.subject}
              disabled={disabled}
              onChange={({ target: { value } }) => onChange(() => ({ subject: value }))}
            />
          </FormField>
          <FormField
            layout="setting"
            label={t('adminAccounts.mail.body')}
            about={t('adminAccounts.mail.bodyAbout')}
          >
            <textarea
              className="ui-input w-full"
              rows={8}
              maxLength={100000}
              value={draft.body}
              disabled={disabled}
              onChange={({ target: { value } }) => onChange(() => ({ body: value }))}
            />
          </FormField>
        </>
      ) : (
        TEMPLATE_FIELDS[kind].map(({ field, label, long }) => {
          const Field = long ? 'textarea' : 'input';
          return (
            <FormField key={field} layout="setting" label={t(label)}>
              <Field
                className="ui-input w-full"
                rows={long ? 5 : undefined}
                value={draft.fields[field] ?? ''}
                disabled={disabled}
                onChange={({ target: { value } }) =>
                  onChange(({ fields }) => ({ fields: { ...fields, [field]: value } }))
                }
              />
            </FormField>
          );
        })
      )}
    </Section>
  );
}

/** The preview beside it says when access is gone. */
const ignoreDenial = () => {};

function PeopleRows({ draft, onChange, disabled }: PartProps) {
  const t = useT();
  const { data, error } = useAdminRead(useAdminView(mailPeople), 0, ignoreDenial);
  /** Of the accounts in the chosen states, how many have this access. */
  const peopleWith = (counts: AudienceCount[]) => (access: Draft['admissions'][number]) =>
    counts
      .filter(({ status, admission }) => admission === access && draft.statuses.includes(status))
      .reduce((sum, { count }) => sum + count, 0);
  return (
    <Section
      id="mail-people"
      title={t('adminAccounts.mail.to')}
      about={t('adminAccounts.mail.toAbout')}
    >
      <Choices
        legend={t('adminAccounts.mail.access')}
        options={ADMISSIONS}
        chosen={draft.admissions}
        onToggle={(value) =>
          onChange(({ admissions }) => ({ admissions: toggle(admissions, value) }))
        }
        disabled={disabled}
        countOf={data ? peopleWith(data.counts) : undefined}
      />
      {error !== null && !data && (
        <p className="pb-2 text-xs text-muted">{t('adminAccounts.mail.peopleUnread')}</p>
      )}
      <Choices
        legend={t('adminAccounts.mail.account')}
        options={STATUSES}
        chosen={draft.statuses}
        onToggle={(value) => onChange(({ statuses }) => ({ statuses: toggle(statuses, value) }))}
        disabled={disabled}
      />
    </Section>
  );
}

function TimeRows({
  atTime,
  when,
  onAtTime,
  onWhen,
  disabled,
}: {
  atTime: boolean;
  when: string;
  onAtTime: (atTime: boolean) => void;
  onWhen: (when: string) => void;
  disabled: boolean;
}) {
  const t = useT();
  return (
    <Section id="mail-time" title={t('adminAccounts.mail.when')}>
      <GroupRow label={t('adminAccounts.mail.send')}>
        <SegmentedControl
          kind="radio"
          name="mail-time"
          layout="fill"
          label={t('adminAccounts.mail.send')}
          items={TIMES.map(({ value, label }) => ({ value, label: t(label) }))}
          value={atTime ? 'at' : 'now'}
          held={disabled}
          onChange={(next) => onAtTime(next === 'at')}
        />
      </GroupRow>
      {atTime && (
        <FormField
          layout="setting"
          label={t('adminAccounts.mail.dateAndTime')}
          about={t('adminAccounts.mail.zoneAbout')}
        >
          <input
            className="ui-input w-full"
            type="datetime-local"
            min={earliestMinute()}
            max={LATEST_MINUTE}
            value={when}
            disabled={disabled}
            onChange={(event) => onWhen(event.target.value)}
          />
        </FormField>
      )}
    </Section>
  );
}

/** The words for a number of people: one has its own. */
function useCounted() {
  const { t } = useLocale();
  return (
    one: TranslationKey,
    many: TranslationKey,
    count: number,
    vars: Record<string, string> = {},
  ) => t(count === 1 ? one : many, { ...vars, count });
}

/** Whether the server may have made the message although it did not say so. */
function mayHaveGone(cause: unknown): boolean {
  if (!(cause instanceof APIError)) return true;
  if (cause.code === 'email_unavailable') return false;
  return cause.statusCode === undefined || cause.statusCode >= 500;
}

function SendButton({
  scheduled,
  count,
  disabled,
  waiting,
  busy,
  onSend,
}: {
  scheduled: boolean;
  count: number | null;
  disabled: boolean;
  /** Its preview is still on its way. */
  waiting: boolean;
  busy: boolean;
  onSend: () => void;
}) {
  const t = useT();
  const counted = useCounted();
  let words = t(scheduled ? 'adminAccounts.mail.schedule' : 'adminAccounts.mail.send');
  if (count !== null && scheduled)
    words = counted('adminAccounts.mail.scheduleForOne', 'adminAccounts.mail.scheduleFor', count);
  else if (count !== null)
    words = counted('adminAccounts.mail.sendToOne', 'adminAccounts.mail.sendTo', count);
  const held = waiting || busy;
  return (
    <button
      type="button"
      className="ui-button ui-button-primary ui-button-held"
      disabled={disabled}
      aria-disabled={held}
      aria-busy={held}
      onClick={() => {
        if (!held) onSend();
      }}
    >
      {words}
    </button>
  );
}

/** What a mail still needs before the server can show one. */
const emptyReason = ({ statuses, admissions }: Draft): TranslationKey =>
  statuses.length && admissions.length
    ? 'adminAccounts.mail.nothingYet'
    : 'adminAccounts.mail.nobody';

function Preview({
  preview: { shown, cause, retry },
  waitsFor,
}: {
  preview: ReturnType<typeof useMailPreview>;
  waitsFor: TranslationKey | null;
}) {
  const t = useT();
  return (
    <Section
      id="mail-preview"
      title={t('adminAccounts.mail.preview')}
      className="xl:sticky xl:top-6 xl:row-span-2"
    >
      <MailFrame
        sender={shown ? shown.sender : ''}
        subject={shown?.subject ?? null}
        html={shown?.html ?? null}
      >
        {waitsFor && t(waitsFor)}
      </MailFrame>
      {/* What arrives with the answer stands under the mail, which it would move down. */}
      {shown?.delivery_problem && (
        <Notice error className="mt-2">
          {shown.delivery_problem}
        </Notice>
      )}
      {cause !== null && (
        <RetryNotice className="py-2 text-sm" message={getErrorMessage(cause)} onRetry={retry} />
      )}
    </Section>
  );
}

export function AnnouncementForm({
  onSent,
}: {
  /** With the message of an earlier attempt, where that one was over before this one. */
  onSent: (earlier?: string) => void;
}) {
  const { locale, t } = useLocale();
  const counted = useCounted();
  const { written, begun, change: rewrite, attempt, settle, forget, startOver } = useDraft();
  const { draft, atTime, when, doubt } = written;
  // That it can be repeated holds only at a server that takes the key.
  const doubtAt = (takesKey?: boolean) =>
    doubt && t(DOUBTS[doubt === 'repeatable' && !takesKey ? 'unsure' : doubt]);
  const [testSent, setTestSent] = useState(false);
  const actions = useRef<HTMLDivElement>(null);
  const { busy, error, cause, run, fail, clear } = useAction<'send' | 'test'>();
  const { confirm, confirmation } = useConfirm({ cancelLabel: t('adminAccounts.mail.back') });
  const message = previewable(draft);
  const preview = useMailPreview(message);
  // Neither goes with a gap in the text, or where the deployment could not deliver it.
  const refused = !isComplete(draft) || Boolean(preview.shown?.delivery_problem);
  const sendAt = atTime && when ? new Date(when) : null;

  const edit: PartProps['onChange'] = (change) => {
    rewrite((previous) => ({ draft: { ...previous.draft, ...change(previous.draft) } }));
    setTestSent(false);
  };
  /** A new time answers what was said about the last one. */
  const editTime = (change: Pick<Written, 'atTime'> | Pick<Written, 'when'>) => {
    rewrite(() => change);
    if (cause === WHEN_PAST || cause === WHEN_LATE) clear();
  };

  const agreed = ({ recipient_count: count, subject, takes_request_key }: MailPreview) => {
    const earlier = doubtAt(takes_request_key);
    const at = sendAt && dateTime(sendAt.toISOString(), { locale, zone: true });
    const question: [TranslationKey, TranslationKey] = at
      ? ['adminAccounts.mail.confirmScheduleTextOne', 'adminAccounts.mail.confirmScheduleText']
      : ['adminAccounts.mail.confirmSendTextOne', 'adminAccounts.mail.confirmSendText'];
    return confirm({
      title: counted(...question, count, at ? { when: at } : {}),
      children: (
        <>
          <span className="block font-medium text-foreground [overflow-wrap:anywhere]">
            {subject}
          </span>
          {t(at ? 'adminAccounts.mail.untilThen' : 'adminAccounts.mail.noWayBack')}
          {earlier && <span className="mt-2 block text-status-warning">{earlier}</span>}
        </>
      ),
      confirmLabel: at
        ? counted('adminAccounts.mail.scheduleForOne', 'adminAccounts.mail.scheduleFor', count)
        : counted('adminAccounts.mail.sendToOne', 'adminAccounts.mail.sendTo', count),
    });
  };

  const create = async (asked: MailMessage, takesKey: boolean, repeatOnly = false) => {
    // The server measures the time when the message is created, so the time spent agreeing counts.
    const refusal = repeatOnly ? null : refusalOf(sendAt);
    if (refusal) throw refusal;
    const { key, ifUnanswered } = attempt(takesKey);
    let made: MailEntry;
    try {
      made = await createMail(asked, sendAt?.toISOString() ?? null, key, repeatOnly);
    } catch (failure) {
      if (failure instanceof APIError && failure.code === 'not_created') {
        settle({ doubt: null });
        throw WHEN_PAST;
      }
      if (failure instanceof APIError && failure.code === 'request_key_reused') {
        // Another send is another message from here, and its question says so.
        settle({ doubt: 'gone', key: null });
        throw ALREADY_GONE;
      }
      // A clear no settles this attempt, not one before it.
      settle({ doubt: mayHaveGone(failure) ? ifUnanswered : doubt });
      if (failure instanceof APIError && failure.code === 'scheduled_in_past') throw WHEN_PAST;
      throw failure;
    }
    // What an earlier attempt made, cancelled in the list since.
    if (made.status === 'cancelled') {
      settle({ doubt: null, key: null });
      throw WAS_CANCELLED;
    }
    return made;
  };

  /** Says what became of the message, which an earlier attempt may have made and even sent. */
  const finish = async ({ id, status, recipient_count: count }: MailEntry) => {
    forget();
    const over = status === 'sent' || status === 'failed';
    if (status === 'sent') toast.success(t('adminAccounts.mail.alreadySent'));
    else if (status === 'failed') toast.error(t('adminAccounts.mail.alreadyFailed'));
    else if (sendAt && status !== 'sending')
      toast.success(
        counted('adminAccounts.mail.scheduledOne', 'adminAccounts.mail.scheduled', count),
      );
    else toast.success(counted('adminAccounts.mail.queuedOne', 'adminAccounts.mail.queued', count));
    onSent(over ? id : undefined);
    // The form stays held until its page has gone, so that nothing is sent twice.
    await leaving();
  };

  const send = () => {
    setTestSent(false);
    const refusal = refusalOf(sendAt);
    const takesKey = preview.shown?.takes_request_key === true;
    // An earlier attempt may have been accepted in time. Only the server knows, and asking it
    // makes no message.
    const askFirst = refusal === WHEN_PAST && doubt === 'repeatable' && takesKey;
    if (refusal && !askFirst) return fail(refusal);
    const asked = messageOf(draft);
    if (askFirst) return void run(async () => finish(await create(asked, true, true)), 'send');
    void run(async () => {
      // Counted once more: accounts come and go while a message is written.
      const last = await previewMail(asked);
      preview.take(asked, last);
      if (last.delivery_problem || last.recipient_count === 0) {
        // Its button is disabled from now on, which would drop the focus out of the form.
        actions.current?.focus();
        if (last.delivery_problem) return;
        throw NOBODY_NOW;
      }
      if (!(await agreed(last))) return;
      await finish(await create(asked, last.takes_request_key === true));
    }, 'send');
  };

  const test = () => {
    setTestSent(false);
    void run(async () => {
      await testMail(messageOf(draft));
      setTestSent(true);
    }, 'test');
  };

  const discard = async () => {
    const yes = await confirm({
      title: t('adminAccounts.mail.discardTitle'),
      children: t(
        doubt ? DOUBTS[doubt === 'gone' ? 'gone' : 'unsure'] : 'adminAccounts.mail.discardText',
      ),
      confirmLabel: t('adminAccounts.mail.discard'),
      danger: true,
    });
    if (!yes) return;
    startOver();
    clear();
    setTestSent(false);
    actions.current?.focus();
  };

  const held = busy !== false;
  return (
    // The preview stands beside the form, or, where that is too narrow, between it and Send.
    <div className="grid items-start gap-x-12 gap-y-9 xl:grid-cols-[minmax(0,7fr)_minmax(0,6fr)] xl:grid-rows-[auto_1fr]">
      <div className={DETAIL_COLUMN}>
        <MessageRows draft={draft} onChange={edit} disabled={held} />
        <PeopleRows draft={draft} onChange={edit} disabled={held} />
        <TimeRows
          atTime={atTime}
          when={when}
          onAtTime={(next) => editTime({ atTime: next })}
          onWhen={(next) => editTime({ when: next })}
          disabled={held}
        />
      </div>
      <Preview preview={preview} waitsFor={message ? null : emptyReason(draft)} />
      <div
        ref={actions}
        tabIndex={-1}
        role="group"
        aria-label={t('adminAccounts.mail.send')}
        className="flex flex-col gap-3 outline-none"
      >
        {error && <Notice error>{error}</Notice>}
        {doubt && (
          <Notice warning>
            {doubtAt(preview.shown?.takes_request_key)}{' '}
            {doubt !== 'repeatable' && t('adminAccounts.mail.lookFirst')}{' '}
            <Link href="/admin/users/announcements" className={DETAIL_LINK}>
              {t('adminAccounts.mail.title')}
            </Link>
          </Notice>
        )}
        {testSent && <Notice>{t('adminAccounts.mail.testSent')}</Notice>}
        <div className="flex flex-wrap justify-end gap-2">
          {begun && (
            <button
              type="button"
              className="ui-button ui-button-ghost ui-button-held mr-auto"
              aria-disabled={held}
              onClick={() => {
                if (!held) void discard();
              }}
            >
              {t('adminAccounts.mail.discard')}
            </button>
          )}
          <button
            type="button"
            className="ui-button ui-button-secondary ui-button-held"
            // What the preview says would refuse this message refuses a test too.
            disabled={refused}
            aria-disabled={held}
            onClick={test}
          >
            {t('adminAccounts.mail.test')}
          </button>
          <SendButton
            scheduled={atTime}
            count={preview.count}
            disabled={
              refused || preview.cause !== null || preview.count === 0 || (atTime && !sendAt)
            }
            waiting={preview.current === null}
            busy={held}
            onSend={send}
          />
        </div>
      </div>
      {confirmation}
    </div>
  );
}
