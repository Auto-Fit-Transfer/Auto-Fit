import type { RunningCoordinate, RunningCourse } from '@/src/api/running';

export function validCoordinate(value: unknown): value is RunningCoordinate {
  if (!value || typeof value !== 'object') return false;
  const point = value as Partial<RunningCoordinate>;
  return typeof point.latitude === 'number' && Number.isFinite(point.latitude)
    && point.latitude >= -90 && point.latitude <= 90
    && typeof point.longitude === 'number' && Number.isFinite(point.longitude)
    && point.longitude >= -180 && point.longitude <= 180;
}

export function routePoints(course: RunningCourse): RunningCoordinate[] {
  if (!Array.isArray(course.path)) return [];
  return course.path.filter(validCoordinate);
}

export function hasRenderablePath(course: RunningCourse): boolean {
  return routePoints(course).length >= 2;
}

// Official courses nest coordinates as { name, address, coordinate }; named waypoints have none.
export function pointCoordinate(value: unknown): RunningCoordinate | null {
  const point = validCoordinate(value) ? value : (value as { coordinate?: unknown } | null | undefined)?.coordinate;
  return validCoordinate(point) ? { latitude: point.latitude, longitude: point.longitude } : null;
}

export function previewRouteInput(course: RunningCourse) {
  const start = pointCoordinate(course.start);
  const end = pointCoordinate(course.end);
  if (!start || !end) return null;
  // Official waypoints are usually names only, so the route can differ from the course; the screen says so.
  const waypoints = (course.waypoints ?? []).map(pointCoordinate).filter((point) => point !== null);
  // A loop with no usable waypoints has nothing to route: the walking route API rejects it (502).
  const sameEnds = Math.abs(start.latitude - end.latitude) < 0.0001 && Math.abs(start.longitude - end.longitude) < 0.0001;
  if (sameEnds && !waypoints.length) return null;
  return { start, end, waypoints };
}

export function canPreviewRoute(course: RunningCourse) {
  return previewRouteInput(course) !== null;
}

// A course the app can never draw: it needs a route drawn from its ends but has none to draw from (a loop with only
// a name between, 11/30 '생용 누리길'), or it should carry its own route and does not. Such a course can't be kept or run,
// so the list leaves it out. Same rules as the course screen's notices.
export function courseNeverDrawable(course: RunningCourse) {
  const source = course.source?.source_type ?? course.source_type;
  if (hasRenderablePath(course)) return false;
  if (course.requires_route_validation === true) return !canPreviewRoute(course);
  return source === 'official_gpx' || source === 'auto_generated';
}

const courseDifficultyLabels: Record<string, string> = {
  easy: '쉬움',
  moderate: '보통',
  hard: '어려움',
};

// 'unknown' and values outside the contract show nothing rather than an English code.
export function courseDifficultyLabel(value: unknown): string | null {
  return typeof value === 'string' ? courseDifficultyLabels[value] ?? null : null;
}

export function routePolyline(
  points: RunningCoordinate[], width = 320, height = 180,
  boundsPoints: RunningCoordinate[] = points,
): string {
  if (points.length < 2) return '';
  const averageLatitude = boundsPoints.reduce((sum, point) => sum + point.latitude, 0) / boundsPoints.length;
  const longitudeScale = Math.max(0.01, Math.cos(averageLatitude * Math.PI / 180));
  const xs = boundsPoints.map((point) => point.longitude * longitudeScale);
  const ys = boundsPoints.map((point) => point.latitude);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  const minY = Math.min(...ys), maxY = Math.max(...ys);
  const rangeX = Math.max(maxX - minX, 0.000001);
  const rangeY = Math.max(maxY - minY, 0.000001);
  const scale = Math.min((width - 36) / rangeX, (height - 36) / rangeY);
  const xPad = (width - rangeX * scale) / 2;
  const yPad = (height - rangeY * scale) / 2;
  return points.map((point) =>
    `${(xPad + (point.longitude * longitudeScale - minX) * scale).toFixed(1)},${(height - yPad - (point.latitude - minY) * scale).toFixed(1)}`,
  ).join(' ');
}
