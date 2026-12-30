import { amountInWords } from '@/lib/amounts';

/** A value in its setting's unit, in the largest whole unit that fits. */
export function formatSettingValue(definition: { unit?: string }, value: number): string {
  if (definition.unit === 'seconds') {
    if (Number.isInteger(value) && value > 0) {
      if (value % 86_400 === 0) return `${value / 86_400} d`;
      if (value % 3_600 === 0) return `${value / 3_600} h`;
      if (value % 60 === 0) return `${value / 60} min`;
    }
    return `${value} s`;
  }
  if (definition.unit === 'MiB') {
    return Number.isInteger(value) && value > 0 && value % 1024 === 0
      ? `${value / 1024} GiB`
      : `${value} MiB`;
  }
  if (definition.unit === 'KiB') return `${value} KiB`;
  if (definition.unit === 'millicores') return `${value / 1000} vCPU`;
  return amountInWords(value, definition.unit);
}
