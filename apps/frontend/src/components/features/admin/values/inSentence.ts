/** A name inside a sentence: `secret access key`, and `SMTP password` as it is. */
export const inSentence = (label: string) =>
  /^[A-Z][a-z]+\b/.test(label) ? label.charAt(0).toLowerCase() + label.slice(1) : label;
