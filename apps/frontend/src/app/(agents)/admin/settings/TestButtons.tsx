'use client';

import type { ReactNode } from 'react';
import toast from 'react-hot-toast';

import { Button } from '@/components/ui/Button';
import { ErrorText } from '@/components/ui/ErrorText';
import { testMail, type MailMessage } from '@/lib/api/accountAdmin';
import { sendTestAlert } from '@/lib/api/adminConfiguration';
import { useAction, type Action } from '@/lib/useAction';

/** Sent to the administrator who asks only; the audience is what the request has to name. */
const TEST_MAIL: MailMessage = {
  template_key: null,
  template_vars: {},
  subject: 'Test email',
  body_markdown: 'This is a test from Settings. Email from this service reaches you.',
  target_statuses: ['active'],
  target_admissions: ['approved'],
};

/** Sends with what is saved, so it waits while something in the group is not. */
function SendTest({
  action,
  onSend,
  unsaved,
  what,
}: {
  action: Action<never>;
  onSend: () => Promise<unknown>;
  unsaved: boolean;
  what: string;
}) {
  return (
    <Button
      look="ghost"
      size="compact"
      aria-label={`Send a test ${what}`}
      title={unsaved ? 'Save the changes first' : undefined}
      busy={Boolean(action.busy)}
      held={unsaved}
      onClick={() => void action.run(onSend)}
    >
      Send a test
    </Button>
  );
}

const failure = (action: Action<never>): ReactNode =>
  action.error ? (
    <ErrorText role="alert" className="py-2 text-sm">
      {action.error}
    </ErrorText>
  ) : null;

/** The buttons beside Email and Alerts, and what a failed test says under the heading. */
export function useTests(unsavedIn: (group: string) => boolean) {
  const mail = useAction();
  const alert = useAction();
  const sendMail = async () => {
    await testMail(TEST_MAIL);
    toast.success('Test email sent to your address', { id: 'settings-test-mail' });
  };
  const sendAlert = async () => {
    const id = 'settings-test-alert';
    toast.loading('Sending a test alert. This can take up to 30 seconds.', { id });
    try {
      const { delivered, message } = await sendTestAlert();
      if (!delivered) throw new Error(message);
      toast.success('Test alert sent', { id });
    } catch (cause) {
      toast.dismiss(id);
      throw cause;
    }
  };
  return {
    Email: {
      actions: (
        <SendTest action={mail} onSend={sendMail} unsaved={unsavedIn('Email')} what="email" />
      ),
      before: failure(mail),
    },
    Alerts: {
      actions: (
        <SendTest action={alert} onSend={sendAlert} unsaved={unsavedIn('Alerts')} what="alert" />
      ),
      before: failure(alert),
    },
  };
}
