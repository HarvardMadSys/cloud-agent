'use client';

import { useId, useState } from 'react';
import { useT } from '@/components/providers';
import { Disclosing } from '@/components/ui/Disclosing';
import { PopupChevron } from '@/components/ui/PopupChevron';
import type { KeptSignIn, SubscriptionSnapshot } from '@/lib/api/subscriptionLogins';
import { accountPlanName, quotaSummaryWindow } from '@/lib/subscriptionQuotaFormat';
import { SubscriptionMark } from '../agents/SubscriptionMark';
import { SettingsRow } from './layout';
import { QuotaSummary, SubscriptionQuotaBars } from './SubscriptionQuotaBars';

export interface SubscriptionEntry extends KeptSignIn {
  keepable: boolean;
  signedIn: boolean;
  offered: boolean;
}

interface RowProps {
  item: SubscriptionEntry;
  snapshot?: SubscriptionSnapshot;
  now: number;
  busy: boolean;
  onSignIn: () => void;
  onForget: () => void;
}

function ForgetButton({ item, busy, onForget }: RowProps) {
  const t = useT();
  return (
    <button
      type="button"
      data-focus={item.offered ? undefined : item.runtime}
      className="ui-button ui-button-secondary ui-button-held shrink-0"
      aria-disabled={busy}
      aria-label={t('subscription.keptForgetLabel', { agent: item.agent, account: item.account })}
      onClick={onForget}
    >
      {t('subscription.keptForget')}
    </button>
  );
}

function SubscriptionDetails(props: RowProps) {
  const { item, snapshot, now, busy, onSignIn } = props;
  const t = useT();
  if (!item.keepable) {
    return (
      <>
        <p>{t('subscription.taskLoginInfo')}</p>
        {snapshot?.windows.length ? (
          <>
            <p className="font-medium">
              {t('subscription.lastTask')} · {accountPlanName(item.account, snapshot.plan_tier)}
            </p>
            <SubscriptionQuotaBars snapshot={snapshot} now={now} />
          </>
        ) : null}
      </>
    );
  }
  return (
    <>
      {snapshot?.account_label ? (
        <p className="break-all text-foreground">{snapshot.account_label}</p>
      ) : null}
      {snapshot?.windows.length ? (
        <SubscriptionQuotaBars snapshot={snapshot} now={now} />
      ) : (
        <p>
          {t(item.runtime === 'codex' ? 'subscription.quotaPending' : 'subscription.quotaUnknown')}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="ui-button ui-button-secondary ui-button-held shrink-0"
          aria-disabled={busy}
          onClick={() => {
            if (!busy) onSignIn();
          }}
        >
          {t('subscription.signInAgain')}
        </button>
        <ForgetButton {...props} />
      </div>
    </>
  );
}

/** One primary action per row. Contact details and historical usage only appear on request. */
export function SubscriptionRow(props: RowProps) {
  const { item, snapshot, now, onSignIn } = props;
  const [expanded, setExpanded] = useState(false);
  const id = useId();
  const t = useT();
  const { agent, account, runtime } = item;

  // A saved login may outlive a deployment's offer. It can still be removed.
  if (!item.offered)
    return (
      <SettingsRow as="li" plain title={t('subscription.keptItem', { agent, account })}>
        <ForgetButton {...props} />
      </SettingsRow>
    );
  if (item.keepable && !item.signedIn)
    return (
      <li className="flex min-h-14 items-center gap-2.5 px-4 py-2 text-[13px]">
        <SubscriptionMark runtime={runtime} />
        <span className="min-w-0 flex-1 truncate font-medium">{agent}</span>
        <button
          type="button"
          data-focus={runtime}
          onClick={onSignIn}
          aria-label={t('subscription.signIn', { account })}
          className="ui-button ui-button-secondary shrink-0"
        >
          {t('subscription.signInAction')}
        </button>
      </li>
    );

  const quota = item.keepable ? quotaSummaryWindow(snapshot, now) : undefined;
  const title = item.keepable
    ? `${agent} · ${accountPlanName(account, snapshot?.plan_tier)}`
    : agent;
  return (
    <Disclosing as="li" open={expanded}>
      <button
        type="button"
        data-focus={runtime}
        aria-expanded={expanded}
        aria-controls={expanded ? id : undefined}
        onClick={() => setExpanded(!expanded)}
        className="ui-focus-ring flex min-h-14 w-full items-center gap-2.5 px-4 py-2 text-left text-[13px] hover:bg-surface-hover"
      >
        <SubscriptionMark runtime={runtime} />
        <span className="min-w-0 flex-1 truncate font-medium" title={title}>
          {title}
        </span>
        {quota ? (
          <QuotaSummary win={quota} now={now} bar />
        ) : (
          <span className="shrink-0 text-xs text-secondary">
            {t(item.keepable ? 'subscription.signedIn' : 'subscription.perTaskSignIn')}
          </span>
        )}
        <PopupChevron open={expanded} />
      </button>
      {expanded ? (
        <div
          id={id}
          data-disclosure-body=""
          className="space-y-3 px-4 pb-4 pt-1 text-[13px] leading-5 text-secondary sm:pl-[42px]"
        >
          <SubscriptionDetails {...props} />
        </div>
      ) : null}
    </Disclosing>
  );
}
