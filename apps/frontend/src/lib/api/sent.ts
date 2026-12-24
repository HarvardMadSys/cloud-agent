/**
 * A response as the server sends it. The schema marks a field that has a default optional, but the
 * server writes every field, defaults included; use this only for a route that leaves none out.
 */
export type Sent<T> = T extends readonly (infer Item)[]
  ? Sent<Item>[]
  : T extends object
    ? { [Key in keyof T]-?: Sent<T[Key]> }
    : T;
