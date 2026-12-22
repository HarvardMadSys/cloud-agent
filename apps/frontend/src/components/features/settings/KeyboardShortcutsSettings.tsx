'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { Fragment, useRef, useState } from 'react';
import { useAuth, useT } from '@/components/providers';
import {
  DEFAULT_KEYBOARD_SHORTCUTS,
  SHORTCUT_ACTIONS,
  SHORTCUT_LABELS,
  TRAJECTORY_KEYS,
  TRAJECTORY_KEY_LABELS,
  chordLabel,
  hasPrimaryModifier,
  isReservedShortcut,
  shortcutConflict,
  shortcutLabel,
  singleKeyLabel,
  type KeyboardShortcuts,
  type ShortcutAction,
  type ShortcutBinding,
} from '@/lib/keyboardShortcuts';
import { useApplePlatform, useKeyboardShortcuts } from './keyboardShortcutPreferences';
import { SettingsGroup, SettingsRow, SettingsSection, Switch } from './layout';
import { useSingleKeysPreference } from './singleKeysPreference';

function builtInShortcuts(apple: boolean) {
  return [
    ['send', 'Enter'],
    ['newline', 'Shift + Enter'],
    ['sendNow', chordLabel('Enter', apple)],
    ['stop', 'Esc'],
  ] as const;
}

/** The primary modifier by the name its key carries. */
function modifierName(apple: boolean): string {
  return apple ? 'Command' : 'Ctrl';
}

const KEYCAP =
  'inline-flex h-6 min-w-6 items-center justify-center rounded-md border border-border border-b-2 bg-surface px-1.5 font-sans text-xs font-medium text-foreground/80';

/** A chord such as "Ctrl + Shift + B", one keycap per key; the plus signs are read, not drawn. */
function Keys({ id, chord }: { id?: string; chord: string }) {
  return (
    <span id={id} className="inline-flex items-center gap-1">
      {chord.split(' + ').map((key, index) => (
        <Fragment key={index}>
          {index > 0 ? <span className="sr-only"> + </span> : null}
          {/* `f e` is two keys, pressed one after the other. */}
          {key.split(' ').map((cap, at) => (
            <kbd key={at} className={KEYCAP}>
              {cap}
            </kbd>
          ))}
        </Fragment>
      ))}
    </span>
  );
}

/** A fixed shortcut: what it does, and its keys. */
function FixedShortcut({ label, chord }: { label: string; chord: string }) {
  return (
    <SettingsRow as="li" plain title={label}>
      <Keys chord={chord} />
    </SettingsRow>
  );
}

function ShortcutRow({
  action,
  shortcuts,
  disabled,
  onChange,
}: {
  action: ShortcutAction;
  shortcuts: KeyboardShortcuts;
  disabled: boolean;
  onChange: (binding: ShortcutBinding | null) => void;
}) {
  const t = useT();
  const apple = useApplePlatform();
  const [recording, setRecording] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const label = t(SHORTCUT_LABELS[action]);
  const binding = shortcuts[action];
  const errorId = `shortcut-${action}-error`;

  function finish() {
    setRecording(false);
    setError(null);
    requestAnimationFrame(() => trigger.current?.focus());
  }

  return (
    <SettingsRow
      title={label}
      description={t(`settings.shortcuts.${action}Help`)}
      details={
        error ? (
          <ErrorText id={errorId} role="alert" className="max-w-lg text-[13px] leading-5">
            {error}
          </ErrorText>
        ) : null
      }
    >
      {recording ? (
        <input
          autoFocus
          readOnly
          data-shortcut-recorder
          aria-label={t('settings.shortcuts.record', { action: label })}
          aria-describedby={`shortcut-recording-help${error ? ` ${errorId}` : ''}`}
          aria-invalid={Boolean(error)}
          value={t('settings.shortcuts.pressKeys')}
          className="ui-input h-8 w-44 max-w-full text-[13px] [@media(pointer:coarse)]:h-11"
          onBlur={() => {
            setRecording(false);
            setError(null);
          }}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
            if (event.key === 'Tab') return;
            event.preventDefault();
            event.stopPropagation();
            if (event.key === 'Escape') {
              finish();
              return;
            }
            if (event.repeat || ['Meta', 'Control', 'Shift', 'Alt'].includes(event.key)) return;
            if (!hasPrimaryModifier(event) || event.altKey || !/^[a-z]$/i.test(event.key)) {
              setError(t('settings.shortcuts.invalid', { modifier: modifierName(apple) }));
              return;
            }
            const next = { key: event.key.toLowerCase(), shift: event.shiftKey };
            if (isReservedShortcut(next)) {
              setError(t('settings.shortcuts.reserved'));
              return;
            }
            const conflict = shortcutConflict(shortcuts, action, next);
            if (conflict) {
              setError(t('settings.shortcuts.conflict', { action: t(SHORTCUT_LABELS[conflict]) }));
              return;
            }
            onChange(next);
            finish();
          }}
        />
      ) : (
        <button
          ref={trigger}
          type="button"
          disabled={disabled}
          aria-label={t('settings.shortcuts.change', { action: label })}
          aria-describedby={`shortcut-${action}-binding`}
          onClick={() => setRecording(true)}
          className="ui-focus-ring inline-flex min-h-8 items-center rounded-lg px-1.5 transition-colors hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
        >
          {binding ? (
            <Keys id={`shortcut-${action}-binding`} chord={shortcutLabel(binding, apple)} />
          ) : (
            <span id={`shortcut-${action}-binding`} className="text-[13px] leading-5 text-muted">
              {t('settings.shortcuts.disabled')}
            </span>
          )}
        </button>
      )}
      <button
        type="button"
        disabled={disabled || !binding}
        aria-label={t('settings.shortcuts.disableAction', { action: label })}
        onClick={() => {
          onChange(null);
          finish();
        }}
        className="ui-button ui-button-ghost ui-ghost-end min-h-8 disabled:cursor-not-allowed disabled:opacity-40 [@media(pointer:coarse)]:min-h-11"
      >
        {t('settings.shortcuts.disable')}
      </button>
    </SettingsRow>
  );
}

export function KeyboardShortcutsSettings() {
  const { state } = useAuth();
  const userId = state.user?.id;
  const t = useT();
  const apple = useApplePlatform();
  const [shortcuts, update] = useKeyboardShortcuts(userId);
  const [singleKeys, setSingleKeys] = useSingleKeysPreference(userId);
  const customized =
    !singleKeys || JSON.stringify(shortcuts) !== JSON.stringify(DEFAULT_KEYBOARD_SHORTCUTS);

  return (
    <>
      <SettingsSection
        title={t('settings.shortcuts.navigation')}
        description={
          <span id="shortcut-recording-help">
            {t('settings.shortcuts.recordingHelp', { modifier: modifierName(apple) })}
          </span>
        }
        action={
          <button
            type="button"
            disabled={!userId || !customized}
            onClick={() => {
              update(DEFAULT_KEYBOARD_SHORTCUTS);
              setSingleKeys(true);
            }}
            className="ui-button ui-button-ghost ui-ghost-end min-h-8 disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
          >
            {t('settings.shortcuts.reset')}
          </button>
        }
      >
        <SettingsGroup>
          {SHORTCUT_ACTIONS.map((action) => (
            <ShortcutRow
              key={`${userId}:${action}`}
              action={action}
              shortcuts={shortcuts}
              disabled={!userId}
              onChange={(binding) => update({ ...shortcuts, [action]: binding })}
            />
          ))}
        </SettingsGroup>
      </SettingsSection>
      <SettingsSection title={t('settings.shortcuts.builtIn')}>
        <SettingsGroup as="ul">
          {builtInShortcuts(apple).map(([action, keys]) => (
            <FixedShortcut key={action} label={t(`settings.shortcuts.${action}`)} chord={keys} />
          ))}
        </SettingsGroup>
      </SettingsSection>
      <SettingsSection title={t('settings.shortcuts.trajectory')}>
        <SettingsGroup as="ul">
          <SettingsRow
            as="li"
            title={t('settings.shortcuts.singleKeys')}
            titleId="shortcut-single-keys"
            description={t('settings.shortcuts.singleKeysHelp', { modifier: modifierName(apple) })}
            descriptionId="shortcut-single-keys-help"
          >
            <Switch
              checked={singleKeys}
              disabled={!userId}
              onChange={setSingleKeys}
              aria-labelledby="shortcut-single-keys"
              aria-describedby="shortcut-single-keys-help"
            />
          </SettingsRow>
          {TRAJECTORY_KEYS.map(({ action, key }) => (
            <FixedShortcut
              key={action}
              label={t(TRAJECTORY_KEY_LABELS[action])}
              chord={singleKeyLabel(key)}
            />
          ))}
        </SettingsGroup>
      </SettingsSection>
    </>
  );
}
