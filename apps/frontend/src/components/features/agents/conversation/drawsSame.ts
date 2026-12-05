import { isValidElement, type ReactNode } from 'react';

/** A plain record, such as a tool chip's `{ event, blockKey }`, compared field by field. */
function sameRecord(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (!left || !right || typeof left !== 'object' || typeof right !== 'object') return false;
  if (Array.isArray(left) || Array.isArray(right) || isValidElement(left) || isValidElement(right))
    return false;
  const one = left as Record<string, unknown>;
  const other = right as Record<string, unknown>;
  const keys = Object.keys(one);
  return (
    keys.length === Object.keys(other).length &&
    keys.every((key) => Object.hasOwn(other, key) && one[key] === other[key])
  );
}

/** A prop: the same value, or a list of the same items, one level deep. */
function sameProp(left: unknown, right: unknown): boolean {
  return (
    left === right ||
    (Array.isArray(left) &&
      Array.isArray(right) &&
      left.length === right.length &&
      left.every((item, index) => sameRecord(item, right[index])))
  );
}

/**
 * Whether two rendered nodes draw the same: the same element types and keys,
 * props that are the same values (a list of records compared item by item),
 * and children compared the same way.
 *
 * A running turn draws its transcript again for every streamed event, building
 * each section's rows as new elements; a section whose rows read as they did
 * is then left as it was instead of being drawn again row by row.
 */
export function drawsSame(left: ReactNode, right: ReactNode): boolean {
  if (left === right) return true;
  if (Array.isArray(left) || Array.isArray(right)) {
    return (
      Array.isArray(left) &&
      Array.isArray(right) &&
      left.length === right.length &&
      left.every((node, index) => drawsSame(node, right[index]))
    );
  }
  if (!isValidElement(left) || !isValidElement(right)) return false;
  if (
    left.type !== right.type ||
    left.key !== right.key ||
    (left as { ref?: unknown }).ref !== (right as { ref?: unknown }).ref
  )
    return false;
  const one = left.props as Record<string, unknown>;
  const other = right.props as Record<string, unknown>;
  const keys = Object.keys(one);
  return (
    keys.length === Object.keys(other).length &&
    keys.every(
      (key) =>
        Object.hasOwn(other, key) &&
        (key === 'children'
          ? drawsSame(one.children as ReactNode, other.children as ReactNode)
          : sameProp(one[key], other[key])),
    )
  );
}
