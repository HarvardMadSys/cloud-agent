import { settingHref } from '../../overview/security';

/** Encrypts the credentials of accounts, keys and setups. */
export const ENCRYPTION_KEY = settingHref('compute_encryption_key');
/** Signs what hosts and workers send. */
export const SIGNING_KEY = settingHref('control_signing_secret');
