'use client';
import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers/LocaleProvider';
import { PasswordInput, PasswordRules } from './PasswordInput';
export function NewPasswordFields({
  password,
  confirm,
  label,
  onPassword,
  onConfirm,
}: {
  password: string;
  confirm: string;
  /** Names the first field where the form also asks for the current password. */
  label?: string;
  onPassword: (v: string) => void;
  onConfirm: (v: string) => void;
}) {
  const t = useT();
  return (
    <>
      <FormField
        label={label ?? t('account.password')}
        hint={<PasswordRules value={password} hint={t('account.passwordRules')} />}
      >
        <PasswordInput
          id="password"
          className="ui-input w-full"
          autoComplete="new-password"
          required
          minLength={8}
          maxLength={1024}
          value={password}
          onChange={(e) => onPassword(e.target.value)}
        />
      </FormField>
      <FormField label={t('account.confirmPassword')}>
        <PasswordInput
          id="confirm-password"
          className="ui-input w-full"
          autoComplete="new-password"
          required
          maxLength={1024}
          value={confirm}
          onChange={(e) => onConfirm(e.target.value)}
        />
      </FormField>
    </>
  );
}
