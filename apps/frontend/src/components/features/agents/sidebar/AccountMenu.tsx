'use client';

import { useEffect, useRef, useState, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import toast from 'react-hot-toast';
import { useOpenAbout } from '@/components/AboutProvider';
import { useAuth, useT } from '@/components/providers';
import { preloadLandingPage } from '@/components/features/landing/preloadLandingPage';
import { AvatarImage } from '@/components/features/profile/AvatarImage';
import { accountDisplayName } from '@/components/features/profile/accountName';
import { useUserProfile } from '@/components/features/profile/useUserProfile';
import { MoreIcon } from '@/components/ui/icons';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import type { AccountIdentity } from '@/lib/api/accounts';
import type { UserProfile } from '@/lib/api/userProfile';
import { whenIdle } from '@/lib/whenIdle';
import { DeferredAccountMenuPanel } from './DeferredAccountMenuPanel';
import { SubscriptionDock } from './SubscriptionDock';

/** Centred on its button, and as tall as its links need. */
const PLACEMENT = {
  align: 'center',
  gap: 6,
  width: 248,
  maxHeight: 600,
  preferredHeight: 600,
} as const;

/**
 * How the menu names the signed-in account once its profile has answered: `signedInAs` is its
 * email, else its login name or phone; `label` is the account's one name (`accountDisplayName`).
 */
function accountNames(profile: UserProfile | null, identity: AccountIdentity | null | undefined) {
  if (!profile) return { label: '', signedInAs: '' };
  const signedInAs = profile.email || identity?.label || '';
  return { label: accountDisplayName(profile, identity?.user_name, signedInAs), signedInAs };
}

const TRIGGER = {
  sidebar:
    'flex min-h-11 w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-left text-[13.5px] font-medium leading-5 text-foreground',
  header:
    'inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11',
} as const;

const AVATAR = 'flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-border';
const AVATAR_SIZE = { sidebar: 'h-6 w-6', header: 'h-7 w-7' } as const;

/** The account's picture, else the first letter of its name. */
function Avatar({
  size,
  profile,
  label,
}: {
  size: string;
  profile: UserProfile | null;
  label: string;
}) {
  const imageDataUrl = profile?.image_data_url ?? undefined;
  const companionDataUrl = profile?.companion_data_url || undefined;
  return (
    <span
      aria-hidden="true"
      className={`${size} ${AVATAR} text-[12px] font-semibold text-secondary`}
    >
      {imageDataUrl || companionDataUrl ? (
        <AvatarImage imageDataUrl={imageDataUrl} companionDataUrl={companionDataUrl} />
      ) : (
        ([...label][0] ?? '·').toUpperCase()
      )}
    </span>
  );
}

/** The menu's place before the account's profile is known: the same size, and nobody's. */
export function AccountMenuOutline({ variant }: { variant: 'sidebar' | 'header' }) {
  return (
    <span aria-hidden="true" className={TRIGGER[variant]}>
      <span className={`${AVATAR_SIZE[variant]} ${AVATAR}`} />
      {variant === 'sidebar' ? (
        <>
          <span className="flex-1" />
          <MoreIcon size={14} className="text-muted" />
        </>
      ) : null}
    </span>
  );
}

type OpenedBy = 'pointer' | 'keyboard';

/**
 * How the menu was opened, or null. Its code is downloaded once the page is idle. A press before it
 * is there opens the menu as it comes, unless the reader has gone elsewhere by then, and the next
 * press after a failed download asks again.
 */
function useOpenedPart(
  part: typeof DeferredAccountMenuPanel,
  trigger: RefObject<HTMLElement | null>,
) {
  const t = useT();
  const [opened, setOpened] = useState<OpenedBy | null>(null);
  const [asked, setAsked] = useState<OpenedBy | null>(null);
  useEffect(() => whenIdle(() => void part.load().catch(() => undefined)), [part]);
  useEffect(() => {
    if (!asked) return undefined;
    let current = true;
    const settle = () => {
      if (current) setAsked(null);
      return current;
    };
    part.load().then(
      () => settle() && setOpened(asked),
      () => settle() && toast.error(t('common.partFailed'), { id: 'account-menu' }),
    );
    return () => {
      current = false;
    };
  }, [part, asked, t]);
  const forget = () => setAsked(null);
  useDismissOutside(asked !== null, [trigger], forget);
  useTopLayerEscape(asked !== null, forget, trigger);
  return {
    opened,
    open: (by: OpenedBy) => (part.arrived() ? setOpened(by) : setAsked(by)),
    close: (returnFocus = true) => {
      setOpened(null);
      if (returnFocus) trigger.current?.focus();
    },
  };
}

/**
 * The signed-in account and everything about it: preferences, help, About, signing out, and the way
 * to My settings, Usage and Admin. `sidebar` is the full row at the bottom of the task list;
 * `header` is the avatar alone, for when that list is hidden.
 */
export function AccountMenu({ variant }: { variant: 'sidebar' | 'header' }) {
  const t = useT();
  const { state } = useAuth();
  const userId = state.user?.id;
  const { profile } = useUserProfile(userId);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const submenu = useRef<HTMLDivElement>(null);
  const { opened, open, close } = useOpenedPart(DeferredAccountMenuPanel, trigger);
  const { style, onKeyDown, triggerKeyDown } = usePopupMenu({
    open: opened !== null,
    onOpenChange: (next) => (next ? open('keyboard') : close(false)),
    triggerRef: trigger,
    menuRef: menu,
    submenuRef: submenu,
    placement: PLACEMENT,
    // Opened with the pointer, the panel takes the keys without highlighting a row the pointer has
    // never visited.
    initialFocus: opened === 'pointer' ? 'menu' : 'first',
  });
  const showAbout = useOpenAbout(trigger);
  const { label, signedInAs } = accountNames(profile, state.user?.identity);

  return (
    <>
      <SubscriptionDock account={userId} variant={variant} />
      <button
        ref={trigger}
        type="button"
        aria-haspopup="menu"
        aria-expanded={opened !== null}
        aria-label={label ? `${t('nav.account')}: ${label}` : t('nav.account')}
        title={t('nav.account')}
        onClick={(event) => {
          if (opened) close();
          else open(event.detail === 0 ? 'keyboard' : 'pointer');
        }}
        onKeyDown={triggerKeyDown}
        className={`ui-focus-ring ${TRIGGER[variant]} transition-colors hover:bg-surface-hover ${variant === 'sidebar' && opened ? 'bg-surface-hover' : ''}`}
      >
        <Avatar size={AVATAR_SIZE[variant]} profile={profile} label={label} />
        {variant === 'sidebar' ? (
          <>
            <span className="min-w-0 flex-1 truncate">{label}</span>
            <MoreIcon size={14} className="text-muted" />
          </>
        ) : null}
      </button>
      {opened &&
        createPortal(
          <DeferredAccountMenuPanel
            menuRef={menu}
            submenuRef={submenu}
            showAbout={showAbout}
            // From here, for the same files as the layout needs to show it. In the menu's own code,
            // what About brought would count as there, and the rest would come after signing out.
            preloadLandingPage={preloadLandingPage}
            {...{ style, onKeyDown, signedInAs, close }}
          />,
          document.body,
        )}
    </>
  );
}
