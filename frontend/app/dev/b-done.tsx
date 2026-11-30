import { useLocalSearchParams } from 'expo-router';
import { useState } from 'react';

import type { PostCondition } from '@/src/components/a/WorkoutDoneView';
import type { BodyPart } from '@/src/features/b/bodyParts';
import { DoneView } from '@/src/components/b/DoneView';

// Development only: renewal B's workout result with a sample workout, to look at it without signing in.
// ?state=answered (how it felt is answered, something hurt) | skipped (one move skipped) | bare (the app
// was closed in between: only the totals are left) | nopoints (the +5 rule was not met)
// &g=male (the male figure; female by default) &parts=core,lower (the trained parts; core by default, none = no model)
const nothing = () => undefined;

export default function BDoneSample() {
  const { g, parts, state } = useLocalSearchParams<{ g?: string; parts?: string; state?: string }>();
  const body = {
    gender: g === 'male' ? ('male' as const) : ('female' as const),
    parts: (parts ?? 'core').split(',').filter((part): part is BodyPart => part === 'core' || part === 'upper' || part === 'lower'),
  };
  const [difficulty, setDifficulty] = useState<number | null>(state === 'answered' ? 4 : null);
  const [hadPain, setHadPain] = useState(state === 'answered');
  const [areas, setAreas] = useState<string[]>(state === 'answered' ? ['waist'] : []);
  const [change, setChange] = useState<PostCondition>('normal');
  const bare = state === 'bare';
  const skipped = state === 'skipped';
  return (
    <DoneView
      areas={areas}
      body={body}
      button={{ disabled: false, label: '완료' }}
      change={change}
      count={3}
      difficulty={difficulty}
      finished
      hadPain={hadPain}
      kcal={bare ? null : 70}
      minutes={8}
      noPoints={state === 'nopoints'}
      onBack={nothing}
      onChange={setChange}
      onDifficulty={setDifficulty}
      onDone={nothing}
      onHadPain={setHadPain}
      onHistory={nothing}
      onShare={nothing}
      onToggleArea={(area) => setAreas((current) => (current.includes(area) ? current.filter((item) => item !== area) : [...current, area]))}
      rows={bare ? [] : [
        { name: '크런치', text: '3세트 · 20회' },
        { name: '러시안 트위스트', text: skipped ? '건너뜀' : '3세트 중 2세트 · 24회' },
        { name: '플랭크', text: '3세트 · 60초' },
      ]}
      sets={bare ? null : skipped ? 6 : 8}
      tier={{ left: '115점', next: 'ACTIVE까지' }}
      title="코어 루틴"
    />
  );
}
