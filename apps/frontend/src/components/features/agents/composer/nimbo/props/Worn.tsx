import { NIMBO_PROPS, type NimboProp } from '.';

/** The part of what Nimbo wears that goes in `slot`, if the registry has it under `name`. */
export default function Worn({ name, slot }: { name: string; slot: keyof NimboProp }) {
  const Part = NIMBO_PROPS[name]?.[slot];
  return Part ? <Part /> : null;
}
