'use client';

import Link from 'next/link';
import { useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { SUBSCRIPTIONS_HREF } from '@/lib/appPaths';
import { PopupChevron } from '@/components/ui/PopupChevron';
import { MENU_DIVIDER, MENU_ROW } from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import type { AgentConfigApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { accountPlanName } from '@/components/features/agents/subscriptionQuotaFormat';
import { SubscriptionMark } from '../SubscriptionMark';
import type { PreTaskSignInTarget } from '../workspace/PreTaskSignInDialog';
import { COMPOSER_POPOVER_SURFACE } from './composerMenuStyles';
import {
  findSource,
  modelsModeName,
  runtimeSubscription,
} from '@/components/features/agents/models/providedModels';
import type { ComposerModes } from './useComposerMode';
import type { useComposerModel } from './useComposerModel';

export interface AccountProps {
  config: AgentConfigApi | null;
  modes: ComposerModes;
  model: Pick<ReturnType<typeof useComposerModel>, 'destination' | 'choice'>;
  onSignIn: (target: PreTaskSignInTarget) => void;
  onOpenModels: () => void;
}

function accountText({ config, modes, model }: AccountProps, t: Translator) {
  const { plan, planSignIn, runtime } = modes;
  const connection = findSource(config, model.choice.connectionId)?.name;
  if (!plan) {
    const label = connection || t('subscription.connection');
    return { label, detail: '', status: label };
  }
  const account = plan.name;
  if (planSignIn === 'each') {
    const label = `${account} · ${t('subscription.taskLogin')}`;
    return { label, detail: t('subscription.taskLoginInfo'), status: label };
  }
  if (planSignIn === 'once') {
    const label = t('subscription.signIn', { account });
    return { label, detail: t('subscription.planOnce'), status: label };
  }
  if (planSignIn === 'kept') {
    const snapshot = modes.subscriptions.snapshots.get(runtime);
    const status = t('subscription.modeSignedIn', { account });
    return {
      label: accountPlanName(account, snapshot?.plan_tier),
      detail: snapshot?.account_label || status,
      status,
    };
  }
  return {
    label: account,
    detail: t('subscription.planUnknown', { agent: plan.agent }),
    status: account,
  };
}

/** Name any change of agent or model before switching the billing source. */
function alternative({ config, modes, model }: AccountProps, t: Translator) {
  const next = modes.mode === 'subscription' ? 'models' : 'subscription';
  const agent = modes.runtimeFor(next);
  const destination = model.destination(next, agent);
  const detail = [
    modes.agentLabels[agent],
    destination?.model || t('composer.chooseModelPlaceholder'),
  ]
    .filter(Boolean)
    .join(' · ');
  if (next === 'subscription') {
    const plan = runtimeSubscription(config, agent);
    return (
      plan && ({ next, label: t('subscription.usePlan', { name: plan.name }), detail } as const)
    );
  }
  if (!modes.canLeavePlan) return;
  const name = findSource(config, destination?.connectionId)?.name || modelsModeName(config);
  return {
    next,
    label: name ? t('subscription.modeLeaveNamed', { name }) : t('subscription.modeLeave'),
    detail,
  } as const;
}

const CONTROL =
  'ui-focus-ring inline-flex min-h-9 min-w-0 items-center gap-1.5 rounded-md px-2 text-[13px] hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:min-h-11';

/** A separate account control keeps project and billing choices out of the writing toolbar. */
export function TaskAccount(props: AccountProps) {
  const t = useT();
  const { modes, onSignIn, onOpenModels } = props;
  const { plan, runtime, planSignIn } = modes;
  const [open, setOpen] = useState(false);
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { width: 270, maxHeight: 320, align: 'center', gap: 5 },
    initialFocus: 'menu',
  });
  const { label, detail, status } = accountText(props, t);
  const other = open && alternative(props, t);
  const needsLogin = planSignIn === 'once';
  const signIn = () => {
    if (!plan) return;
    setOpen(false);
    if (open) trigger.current?.focus();
    onSignIn({ runtime, agent: plan.agent, account: plan.name });
  };
  const name = (
    <>
      <SubscriptionMark runtime={plan ? runtime : ''} />
      <span className="truncate">{label}</span>
    </>
  );

  return (
    <div className="ml-auto flex min-w-0 max-w-full items-center text-secondary">
      <span id={modes.hintId} className="sr-only">
        {status}
      </span>
      {needsLogin ? (
        <button type="button" className={`${CONTROL} font-medium text-accent`} onClick={signIn}>
          {name}
        </button>
      ) : null}
      <button
        type="button"
        ref={trigger}
        aria-expanded={open}
        aria-haspopup="menu"
        aria-label={`${t('subscription.source')} · ${label}`}
        aria-controls={open ? id : undefined}
        data-task-login={planSignIn === 'each' || undefined}
        className={`${CONTROL} ${needsLogin ? 'shrink-0' : ''}`}
        onClick={() => setOpen(!open)}
        onKeyDown={popup.triggerKeyDown}
      >
        {needsLogin ? null : name}
        {planSignIn === 'each' ? (
          <span data-short-account="" className="hidden truncate">
            <SubscriptionMark runtime={runtime} />
            {t('subscription.taskLogin')}
          </span>
        ) : null}
        <PopupChevron open={open} />
      </button>
      {open ? (
        <div
          ref={menu}
          id={id}
          role="menu"
          tabIndex={-1}
          aria-label={t('subscription.source')}
          className={`${COMPOSER_POPOVER_SURFACE} outline-none`}
          style={popup.style}
          onKeyDown={popup.onKeyDown}
        >
          <div className="space-y-1 px-2.5 py-2 text-[13px]">
            <div className="flex items-center gap-2 font-medium">{name}</div>
            {detail ? (
              <p className="break-words text-xs leading-5 text-secondary">{detail}</p>
            ) : null}
          </div>
          <div role="separator" className={MENU_DIVIDER} />
          {planSignIn === 'kept' ? (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={MENU_ROW}
              onClick={signIn}
            >
              {t('subscription.signInAgain')}
            </button>
          ) : null}
          {other ? (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={MENU_ROW}
              onClick={() => {
                setOpen(false);
                modes.switchMode(other.next);
                onOpenModels();
              }}
            >
              <span className="min-w-0 break-words">
                {other.label}
                <span className="block text-xs leading-5 text-secondary">{other.detail}</span>
              </span>
            </button>
          ) : null}
          <Link
            href={SUBSCRIPTIONS_HREF}
            prefetch={false}
            role="menuitem"
            tabIndex={-1}
            className={MENU_ROW}
            onClick={() => setOpen(false)}
          >
            {t('subscription.manage')}
          </Link>
        </div>
      ) : null}
    </div>
  );
}
