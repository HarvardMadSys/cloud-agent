'use client';

// The People view's own tools, behind one menu at the end of the page head: the sign-up
// rules (email domains approved automatically, and clearing old sign-in
// records) and email announcements to accounts. Each opens its own page.

import { PopupChevron } from '@/components/ui/PopupChevron';
import Link from 'next/link';
import { useId, useRef, useState } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { MENU_ACTIONS, MENU_POSITIONED, MENU_ROW } from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import type { TranslationKey } from '@/lib/i18n/translate';

const TOOLS: { href: string; label: TranslationKey }[] = [
  { href: '/admin/users/policy', label: 'adminAccounts.tool.policy' },
  { href: '/admin/users/mail', label: 'adminAccounts.tool.mail' },
];

export function AccountTools() {
  const t = useT();
  const id = useId();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 4, width: 208, maxWidth: 320, preferredHeight: 80, maxHeight: 320 },
  });
  return (
    <div className="relative">
      <button
        ref={trigger}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
        onKeyDown={popup.triggerKeyDown}
        className="ui-button ui-button-secondary min-h-9"
      >
        {t('adminAccounts.tools')}
        <PopupChevron open={open} />
      </button>
      {open && (
        <div
          id={id}
          ref={menu}
          role="menu"
          aria-label={t('adminAccounts.tools')}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-52`}
          onKeyDown={popup.onKeyDown}
        >
          {TOOLS.map((tool) => (
            <Link
              key={tool.href}
              href={tool.href}
              role="menuitem"
              tabIndex={-1}
              className={MENU_ROW}
              onClick={() => setOpen(false)}
            >
              {t(tool.label)}
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
