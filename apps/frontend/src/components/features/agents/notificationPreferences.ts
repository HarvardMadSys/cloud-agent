'use client';

import { useCallback, useRef } from 'react';
import { accountSetting } from '@/lib/storedSetting';

export interface NotificationPreferences {
  enabled: boolean;
  questions: boolean;
  turns: boolean;
}

/** Browser permission can change without changing the owner's saved opt-in. */
export const NOTIFICATION_PERMISSION_EVENT = 'agent:notification-permission';

function parse(saved: string | null): NotificationPreferences {
  let record: Partial<NotificationPreferences> | null = null;
  try {
    record = JSON.parse(saved ?? 'null') as Partial<NotificationPreferences> | null;
  } catch {}
  return {
    enabled: record?.enabled === true,
    questions: record?.questions !== false,
    turns: record?.turns !== false,
  };
}

const { storageKey, useSetting } = accountSetting('agents.notifications.', parse, JSON.stringify);

export { storageKey as notificationPreferencesStorageKey };

/** Account-scoped browser preferences, shared by Settings and the app monitor. */
export function useNotificationPreferences(
  userId?: string,
): [NotificationPreferences, (update: Partial<NotificationPreferences>) => void] {
  const [preferences, change] = useSetting(userId);
  const account = useRef(userId);
  account.current = userId;
  const update = useCallback(
    (next: Partial<NotificationPreferences>) => {
      // An update asked for under another account is not this one's.
      if (account.current === userId) change((current) => ({ ...current, ...next }));
    },
    [change, userId],
  );
  return [preferences, update];
}
