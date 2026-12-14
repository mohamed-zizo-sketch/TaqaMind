/// <reference types="vite/client" />
// A separate academic build must explicitly opt into the synthetic-only server.
export const academic = import.meta.env.VITE_UPLOAD_PROFILE === 'academic';
export function csvProblem(file: File): string | null {
  if (!file.size || file.size > 8 * 1024 * 1024) return 'CSV must contain data and be at most 8 MiB.';
  const name = file.name.normalize('NFC');
  if (!/^[\p{L}\p{N}][\p{L}\p{N}\p{Mn}\p{Mc} _().-]*\.csv$/iu.test(name) ||
      name.includes('..') || [...name].length > 160) return 'Choose a CSV filename with letters, numbers, spaces, parentheses, dots, underscores or hyphens.';
  return null;
}

export const science = import.meta.env.VITE_UPLOAD_PROFILE === 'bakery_science';

type Unit = readonly [code: string, en: string, ar: string];
export const units: Record<string, readonly Unit[]> = {
  kg: [['kg','Kilograms','كيلوجرام'],['g','Grams','جرام'],['t','Metric tonnes','طن متري']],
  degC: [['degC','Celsius (°C)','درجة مئوية'],['degF','Fahrenheit (°F)','فهرنهايت'],['K','Kelvin','كلفن']],
  min: [['min','Minutes','دقائق'],['s','Seconds','ثوانٍ'],['h','Hours','ساعات'],['ms','Milliseconds','ملّي ثانية']],
};

export function missingFields(required:string[],mapped:string[]){
 return required.filter(k=>!mapped.includes(k));
}

export function acceptsUnit(target: string | null | undefined, value?: string) {
  return !target || !!units[target]?.some(([code]) => code === value);
}


export const bakeryUnits: Readonly<Record<string, string>> = {
  planned_batch_quantity_kg: 'kg',
  planned_raw_material_kg: 'kg',
  planned_processing_temp_c: 'degC',
  planned_processing_duration_min: 'min',
  waste_quantity_kg: 'kg',
};

/** Advisory form validation only. Server-side approval is always required. */
export function inspectMapping(
  columns: readonly string[],
  targets: Readonly<Record<string, string>>,
  options: Readonly<Record<string, string | null>>,
  chosen: Readonly<Record<string, string>>,
  required: string[],
  mode: 'training' | 'prediction' | 'manual',
) {
  const mapped = columns.map(c => Object.hasOwn(targets, c) ? targets[c]! : c);
  const seen = new Set<string>();
  const duplicates = new Set<string>();
  for (const field of mapped) {
    if (seen.has(field)) duplicates.add(field);
    seen.add(field);
  }
  const hasRequired = mode === 'manual' || (required.length > 0 && !missingFields(required, mapped).length);
  const valid = hasRequired && !duplicates.size && mapped.every((field, i) => {
    if (!Object.hasOwn(options, field)) return false;
    if (mode === 'prediction' && (field === 'waste_quantity_kg' || field === 'actual_yield_pct')) return false;
    const value = chosen[columns[i]!];
    return mode === 'manual' ? !options[field] || !!value?.trim() : acceptsUnit(options[field], value);
  });
  return { mapped, duplicates, valid };
}
