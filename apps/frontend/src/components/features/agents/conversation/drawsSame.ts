import { isValidElement, type ReactNode } from 'react';
import { isRecord } from '../trajectory/payload';

function sameRecord(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (!isRecord(left) || !isRecord(right)) return false;
  if (isValidElement(left) || isValidElement(right)) return false;
  const keys = Object.keys(left);
  return (
    keys.length === Object.keys(right).length &&
    keys.every((key) => Object.hasOwn(right, key) && left[key] === right[key])
  );
}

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
 * Whether two rendered nodes draw the same: element types, keys, props (a list of records compared
 * item by item) and children. A running turn builds each section's rows anew for every streamed
 * event, and this leaves an unchanged section as it was.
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
