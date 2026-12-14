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

