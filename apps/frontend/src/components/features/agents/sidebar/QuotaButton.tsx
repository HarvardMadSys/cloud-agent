'use client';

import Link from 'next/link';
import { useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useT } from '@/components/providers';
import { SUBSCRIPTIONS_HREF } from '@/lib/appPaths';
import {
  QuotaSummary,
  SubscriptionQuotaBars,
  useQuotaClock,
} from '@/components/features/settings/SubscriptionQuotaBars';
import { MENU_ACTIONS, MENU_DIVIDER, MENU_POSITIONED, MENU_ROW } from '@/components/ui/menuStyles';
import { PopupChevron } from '@/components/ui/PopupChevron';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import {
  accountPlanName,
  quotaSummaryWindow,
} from '@/components/features/agents/subscriptionQuotaFormat';
import { SubscriptionMark } from '../SubscriptionMark';
import type { QuotaItem } from './SubscriptionDock';

export function QuotaButton({ items }: { items: QuotaItem[] }) {
  const t = useT();
  const now = useQuotaClock();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: panel,
    placement: { width: 316, maxHeight: 430, preferredHeight: 300, gap: 6 },
    initialFocus: 'menu',
  });
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="menu"
        aria-controls={open ? id : undefined}
        ref={trigger}
        onClick={() => setOpen(!open)}
        onKeyDown={popup.triggerKeyDown}
        className="ui-focus-ring flex min-h-9 w-full min-w-0 items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-[13px] font-medium hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11"
      >
        <span className="sr-only">{t('subscription.quota')}</span>
        <span className="min-w-0 flex-1 space-y-2">
          {items.map(({ login, snapshot }) => {
            const win = quotaSummaryWindow(snapshot, now);
            return (
              <span key={login.runtime} className="flex items-center gap-2">
                <SubscriptionMark runtime={login.runtime} />
                <span className="min-w-0 flex-1 truncate">{login.agent}</span>
                {win ? (
                  <QuotaSummary win={win} now={now} />
                ) : (
                  <span className="text-xs text-secondary">
                    {t('subscription.quotaPendingUpdate')}
                  </span>
                )}
              </span>
            );
          })}
        </span>
        <PopupChevron open={!open} />
      </button>
      {open &&
        createPortal(
          <div
            role="menu"
            id={id}
            ref={panel}
            tabIndex={-1}
            aria-label={t('subscription.quota')}
            style={popup.style}
            onKeyDown={popup.onKeyDown}
            className={`${MENU_POSITIONED} ${MENU_ACTIONS} outline-none`}
          >
            {items.map(({ login, snapshot }) => (
              <div className="space-y-3 px-2.5 py-2.5" key={login.runtime}>
                <div className="flex items-center gap-2 text-[13px] font-medium">
                  <SubscriptionMark runtime={login.runtime} />
                  {accountPlanName(login.account, snapshot.plan_tier)}
                </div>
                <SubscriptionQuotaBars snapshot={snapshot} now={now} />
              </div>
            ))}
            <div role="separator" className={MENU_DIVIDER} />
            <Link
              href={SUBSCRIPTIONS_HREF}
              role="menuitem"
              prefetch={false}
              tabIndex={-1}
              className={MENU_ROW}
              onClick={() => setOpen(false)}
            >
              {t('subscription.manage')}
            </Link>
          </div>,
          document.body,
        )}
    </>
  );
}
