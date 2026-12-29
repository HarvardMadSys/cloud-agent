'use client';

import { useCallback, useEffect, useState } from 'react';
import { previewMail, type MailMessage, type MailPreview } from '@/lib/api/accountAdmin';
import { useSettledValue } from '@/lib/useSettledValue';

/** How long after the last key the mail is drawn again. */
const PREVIEW_AFTER_MS = 400;

const audienceKey = (message: MailMessage) =>
  JSON.stringify([message.target_statuses, message.target_admissions]);

/**
 * The message as the server renders it and how many it would reach, asked for again a moment after
 * each change. `current` is only ever the answer for exactly this message.
 */
export function useMailPreview(message: MailMessage | null) {
  const key = message && JSON.stringify(message);
  const settled = useSettledValue(key, PREVIEW_AFTER_MS);
  const [answer, setAnswer] = useState<{ key: string; preview: MailPreview } | null>(null);
  const [failed, setFailed] = useState<{ key: string; cause: unknown } | null>(null);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    if (settled === null) return undefined;
    let left = false;
    previewMail(JSON.parse(settled) as MailMessage).then(
      (preview) => {
        if (left) return;
        setAnswer({ key: settled, preview });
        setFailed(null);
      },
      (cause: unknown) => {
        if (!left) setFailed({ key: settled, cause });
      },
    );
    return () => {
      left = true;
    };
  }, [settled, tries]);

  const current = answer?.key === key ? answer.preview : null;
  const cause = failed?.key === key ? failed.cause : null;
  const sameAudience =
    message !== null &&
    answer !== null &&
    audienceKey(JSON.parse(answer.key) as MailMessage) === audienceKey(message);
  return {
    current,
    /** The last one, for as long as there is a message: kept until the next is here. */
    shown: message ? (answer?.preview ?? null) : null,
    /** How many it would reach; null while that is not known for the people chosen now. */
    count: sameAudience ? answer.preview.recipient_count : null,
    cause,
    retry: useCallback(() => {
      setFailed(null);
      setTries((value) => value + 1);
    }, []),
    /** Takes an answer that was asked for outside, for the message `sent`. */
    take: useCallback((sent: MailMessage, preview: MailPreview) => {
      setAnswer({ key: JSON.stringify(sent), preview });
    }, []),
  };
}
