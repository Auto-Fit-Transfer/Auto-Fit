// The parts the muscle model colours on renewal B's workout result (src/components/b/BodyModel.tsx).
export type BodyPart = 'core' | 'upper' | 'lower';
export type BodyGender = 'male' | 'female';

export const BODY_PARTS: BodyPart[] = ['upper', 'core', 'lower'];
export const PART_NAMES: Record<BodyPart, string> = { upper: '상체', core: '코어', lower: '하체' };
const REGION_PARTS: Record<string, BodyPart[]> = { upper_body: ['upper'], core: ['core'], lower_body: ['lower'], full_body: BODY_PARTS };

// The server's body_regions of the moves done today, as the parts to colour (full_body colours all three).
export function trainedParts(regions: (string[] | undefined)[]): BodyPart[] {
  const found = new Set(regions.flatMap((list) => (list ?? []).flatMap((region) => REGION_PARTS[region] ?? [])));
  return BODY_PARTS.filter((part) => found.has(part));
}
