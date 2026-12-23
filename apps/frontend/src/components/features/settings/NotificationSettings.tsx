'use client';

import { Switch } from '@/components/ui/Switch';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useAuth, useT } from '@/components/providers';
import {
  NOTIFICATION_PERMISSION_EVENT,
  useNotificationPreferences,
} from '@/components/features/agents/notificationPreferences';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';

function supported(): boolean {
  return typeof Notification === 'function' && typeof Notification.requestPermission === 'function';
}

export function NotificationSettings() {
  const { state } = useAuth();
  const userId = state.user?.id;
  const t = useT();
  const [preferences, updatePreferences] = useNotificationPreferences(userId);
  const [permission, setPermission] = useState<NotificationPermission | null>(null);
  const [requesting, setRequesting] = useState(false);
  const [error, setError] = useState(false);
  const currentUser = useRef(userId);
  currentUser.current = userId;
  const mounted = useRef(false);

  // Before the page is painted: until then the permission reads as one the browser does not have.
  useLayoutEffect(() => {
    mounted.current = true;
    const refresh = () => setPermission(supported() ? Notification.permission : null);
    refresh();
    window.addEventListener('focus', refresh);
    return () => {
      mounted.current = false;
      window.removeEventListener('focus', refresh);
    };
  }, []);

  useEffect(() => {
    setError(false);
    setRequesting(false);
  }, [userId]);

  async function enable() {
    if (!supported() || !userId || requesting) return;
    setRequesting(true);
    setError(false);
    try {
      // Browsers require the permission prompt to originate in a user click.
      const next =
        Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission();
      if (!mounted.current || currentUser.current !== userId) return;
      setPermission(next);
      updatePreferences({ enabled: next === 'granted' });
      window.dispatchEvent(new Event(NOTIFICATION_PERMISSION_EVENT));
    } catch {
      if (mounted.current && currentUser.current === userId) setError(true);
    } finally {
      if (mounted.current && currentUser.current === userId) setRequesting(false);
    }
  }

  const enabled = preferences.enabled && permission === 'granted';
  const guidance = error
    ? 'settings.notifications.error'
    : permission === null
      ? 'settings.notifications.unsupported'
      : permission === 'denied'
        ? 'settings.notifications.denied'
        : enabled
          ? 'settings.notifications.enabled'
          : 'settings.notifications.off';

  return (
    <SettingsSection id="settings-notifications" title={t('settings.notifications.title')}>
      <SettingsGroup>
        <SettingsRow
          title={t('settings.notifications.browser')}
          titleId="settings-notifications-browser"
          description={
            <>
              <p id="settings-notifications-help">{t('settings.notifications.description')}</p>
              <p aria-live="polite" className="mt-1">
                {t(guidance)}
              </p>
            </>
          }
        >
          <Switch
            checked={enabled}
            onChange={(next) => {
              if (next) void enable();
              else updatePreferences({ enabled: false });
            }}
            // Off, it is the way to ask the browser: nothing to ask where it cannot answer.
            disabled={!enabled && (!userId || permission === null || permission === 'denied')}
            busy={requesting}
            aria-labelledby="settings-notifications-browser"
            aria-describedby="settings-notifications-help"
          />
        </SettingsRow>
        <SettingsRow
          title={t('settings.notifications.questions')}
          titleId="settings-notifications-questions"
        >
          <Switch
            checked={preferences.questions}
            onChange={(questions) => updatePreferences({ questions })}
            disabled={!userId}
            aria-labelledby="settings-notifications-questions"
          />
        </SettingsRow>
        <SettingsRow
          title={t('settings.notifications.turns')}
          titleId="settings-notifications-turns"
        >
          <Switch
            checked={preferences.turns}
            onChange={(turns) => updatePreferences({ turns })}
            disabled={!userId}
            aria-labelledby="settings-notifications-turns"
          />
        </SettingsRow>
      </SettingsGroup>
    </SettingsSection>
  );
}
