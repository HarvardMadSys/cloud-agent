/** The pages behind Settings → Servers. */
const SERVER_SETTINGS = '/admin/settings/servers';

export const CLOUD_ACCOUNTS = `${SERVER_SETTINGS}/cloud-accounts`;
export const SSH_KEYS = `${SERVER_SETTINGS}/ssh-keys`;
export const SERVER_SETUP = `${SERVER_SETTINGS}/setup`;
export const NEW_SETUP = `${SERVER_SETUP}/new`;

/** Cloud accounts, with the form open to add one of this provider. */
export const addAccountHref = (providerId: string) =>
  `${CLOUD_ACCOUNTS}?add=${encodeURIComponent(providerId)}`;
