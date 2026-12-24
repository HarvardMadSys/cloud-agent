/**
 * A response body as the server sends it. The schema marks a field with a default as optional, but
 * the API serializes every field of its response models, defaults included, so a read has each one.
 * It reaches nested objects and arrays, and the keys of a map the schema types by an enum too: keep
 * `Sent` off a type whose server leaves some of those keys out.
 */
export type Sent<T> = T extends object ? { [K in keyof T]-?: Sent<T[K]> } : T;
