import { describe, expect, it } from 'vitest';
import { bakeryUnits, inspectMapping } from '@/api/csv';

describe('Training and prediction mapping rules', () => {
  const columns = ['الدفعة', 'Weight', 'درجة الحرارة'];
  const targets = { الدفعة: 'batch', Weight: 'mass', 'درجة الحرارة': 'heat' };
  const options = { batch: null, mass: 'kg', heat: 'degC' };
  const chosen = { Weight: 'g', 'درجة الحرارة': 'degF' };
  const required = ['batch', 'mass', 'heat'];

  it('accepts compatible input units and leaves customer choices unchanged', () => {
    const result = inspectMapping(columns, targets, options, chosen, required, 'training');
    expect(result.valid).toBe(true);
    expect(result.mapped).toEqual(required);
    expect(chosen.Weight).toBe('g');
    expect(bakeryUnits.planned_processing_temp_c).toBe('degC');
  });

  it.each(['prediction', 'training'] as const)('rejects unresolved or duplicate %s fields', mode => {
    const result = inspectMapping(columns, { ...targets, Weight: 'heat' }, options, chosen, required, mode);
    expect(result.valid).toBe(false);
    expect([...result.duplicates]).toEqual(['heat']);
    expect(inspectMapping(columns, targets, options, chosen, [], mode).valid).toBe(false);
    expect(inspectMapping(columns, targets, options, chosen, [...required, 'absent'], mode).valid).toBe(false);
    expect(inspectMapping(columns, targets, options, { ...chosen, Weight: 'min' }, required, mode).valid).toBe(false);
  });

  it.each(['waste_quantity_kg', 'actual_yield_pct'])('excludes outcome %s from prediction', field => {
    const input = [field];
    const allowed = { [field]: null };
    expect(inspectMapping(input, {}, allowed, {}, input, 'prediction').valid).toBe(false);
    expect(inspectMapping(input, {}, allowed, {}, input, 'training').valid).toBe(true);
  });

  it('requires an own property on the task contract', () => {
    expect(inspectMapping(['constructor'], {}, {}, {}, ['constructor'], 'training').valid).toBe(false);
  });
});
