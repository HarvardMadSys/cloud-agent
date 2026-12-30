'use client';

import { useRouter } from 'next/navigation';
import { useEffect } from 'react';

import { SIGN_IN_RECORDS_ID } from '../../adminLinks';
import { subjectHref } from '../../settings/subjects';

/**
 * The address of the former page of sign-up rules, which bookmarks and saved links still name. The
 * redirect runs in the browser because the fragment never reaches the server.
 */
export default function FormerSignUpRulesPage() {
  const router = useRouter();
  useEffect(() => {
    const { search, hash } = window.location;
    router.replace(
      hash === '#signin-records'
        ? `/admin/security${search}#${SIGN_IN_RECORDS_ID}`
        : `${subjectHref('sign-in')}${search}#accounts.signup_domains`,
    );
  }, [router]);
  return null;
}
