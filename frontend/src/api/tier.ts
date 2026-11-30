import { apiRequest } from '@/src/api/client';

export function awardTierActivity(
  eventCode: 'meal_log' | 'recommended_workout_completed' | 'health_data_uploaded',
  sourceId: string,
) {
  return apiRequest<{ awarded: boolean; reason: string }>(
    `/api/tier/points/${eventCode}/${encodeURIComponent(sourceId)}`,
    { method: 'POST' },
  );
}

export type HabitTierProgress = {
  policy_version: number;
  points: number;
  tier_code: 'CORE' | 'BALANCE' | 'ACTIVE' | 'FIT' | 'PEAK';
  tier_name: string;
  sublevel: 1 | 2 | 3;
  level_start_points: number;
  next_level_points: number | null;
};

// week_points · week: this week's points in total and a day (back-end 2d19a51, in production since a973bab)
export type HabitTierWeek = { today_points?: number; week_points?: number; week?: { date: string; points: number }[] };
export function getHabitTierProgress() {
  return apiRequest<{ progress: HabitTierProgress } & HabitTierWeek>('/api/tier/progress', { method: 'GET' });
}
