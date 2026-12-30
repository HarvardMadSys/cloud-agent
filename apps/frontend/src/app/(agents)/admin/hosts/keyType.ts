/** Key types as `ssh-keygen -l` names them. */
const KEY_TYPES: Record<string, string> = {
  'ssh-ed25519': 'ED25519',
  'ecdsa-sha2-nistp256': 'ECDSA',
  'ecdsa-sha2-nistp384': 'ECDSA',
  'ecdsa-sha2-nistp521': 'ECDSA',
  'ssh-rsa': 'RSA',
};

/** The type of a key by the word that its public half starts with, as `ssh-ed25519`. */
export const keyType = (word: string) => KEY_TYPES[word] ?? word;
