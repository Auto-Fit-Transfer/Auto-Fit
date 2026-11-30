import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';

import { completeExerciseSession, getLatestExerciseSession, getLatestSavedRoutineSession, recordExerciseDiscomfort, recordExerciseItemResult, type ExerciseDiscomfortInput } from '@/src/api/exercise';
import { awardTierActivity } from '@/src/api/tier';
import { earnsWorkoutPoints, pointsOutcome, recordedMinutes, refusalOutcome, type WorkoutPoints } from '@/src/features/exercise/workoutPoints';
import { msToFirstMinute } from '@/src/features/exercise/savedRoutine';
import { getSupabaseClient } from '@/src/lib/supabase';
import { logError } from '@/src/lib/logError';
import { mergeAdjustedExercises } from './exerciseAdjustment';
import { finishedProgress, retryStop, runStopSequence, SYMPTOM_STOP_REASON } from './stopRecording';

import type { StartedExerciseSession } from './ExerciseRoutineContext';
import type { ExerciseItem, ExerciseRoutine } from './exerciseData';

const DEFAULT_REST_SECONDS = 30;
const COUNT_INTERVALS = {
  fast: 1200,
  normal: 1800,
  slow: 2400,
} as const;

type ApiRecord = Record<string, unknown>;
export type ExerciseCountSpeed = keyof typeof COUNT_INTERVALS;
export type ExerciseSessionPhase =
  'exercise' | 'rest' | 'exercise-completed' | 'all-completed' | 'all-skipped';
export type ExerciseSessionMode = 'reps' | 'timed';

export type ExerciseSessionExercise = ExerciseItem & {
  mode: ExerciseSessionMode;
  sessionItemId: string;
  targetRepetitions: number | null;
  targetSeconds: number | null;
  totalSets: number;
};

export type ExerciseSessionResult = {
  caloriesBurned: number | null;
  completed: boolean;
  completedSets: number;
  elapsedSeconds: number;
  exerciseId: string;
  name: string;
  performedRepetitions: number | null;
  performedWeightKg: number | null;
  sessionItemId: string;
  skipped: boolean;
  skipReason?: string;
};

export type ExerciseSessionState = {
  adjustmentPending: boolean;
  countSpeed: ExerciseCountSpeed;
  currentExerciseIndex: number;
  currentRep: number;
  currentSet: number;
  elapsedExerciseMs: number;
  exercises: ExerciseSessionExercise[];
  exitConfirmationVisible: boolean;
  guideEnabled: boolean;
  lastTickAt: number | null;
  paused: boolean;
  phase: ExerciseSessionPhase;
  repAccumulatorMs: number;
  restRemainingMs: number;
  restTotalMs: number;
  results: ExerciseSessionResult[];
  savedRoutine: string | null; // the saved routine's name; null for the recommended workout
  sessionId: string;
  setRemainingMs: number;
  skipConfirmationVisible: boolean;
};

type ExerciseSessionSummary = {
  calories: number | null;
  completedCount: number;
  durationMinutes: number;
  skippedCount: number;
  totalElapsedSeconds: number;
};

export type SymptomStopReport = Omit<ExerciseDiscomfortInput, 'actionTaken' | 'exerciseItemId'>;

type ExerciseSessionContextValue = {
  addRestSeconds: (seconds: number) => void;
  applyAdjustedItems: (sessionId: string, adjustedItems: unknown[]) => void;
  beginSession: (routine: ExerciseRoutine, startedSession: StartedExerciseSession) => void;
  clearSession: () => void;
  closeExitConfirmation: () => void;
  closeSkipConfirmation: () => void;
  completeCurrentSet: () => void;
  completeSession: () => Promise<ExerciseSessionSummary>;
  currentExercise: ExerciseSessionExercise | null;
  flushPendingResults: () => Promise<void>;
  goToNextExercise: () => void;
  recordSymptomStop: (report: SymptomStopReport) => Promise<void>; // rejects when the server did not take the stop
  retrySymptomStop: (report: SymptomStopReport) => Promise<void>;
  openExitConfirmation: () => void;
  openSkipConfirmation: () => void;
  session: ExerciseSessionState | null;
  setAdjustmentPending: (sessionId: string, pending: boolean) => void;
  skipRest: () => void;
  skipCurrentExercise: () => void;
  summary: ExerciseSessionSummary;
  // Whether the finished workout earned its tier points (null: not finished, or the answer did not arrive).
  workoutPoints: WorkoutPoints;
  toggleGuide: () => void;
  togglePause: () => void;
  cycleCountSpeed: () => void;
};

type ExerciseSessionAction =
  | { type: 'add-rest'; milliseconds: number }
  | { type: 'apply-adjustment'; sessionId: string; adjustedItems: unknown[] }
  | { type: 'set-adjustment-pending'; sessionId: string; pending: boolean; now: number }
  | { type: 'close-exit'; now: number }
  | { type: 'close-skip'; now: number }
  | { type: 'complete-set'; now: number }
  | { type: 'cycle-speed' }
  | { type: 'finish-rest'; now: number }
  | { type: 'next-exercise'; now: number }
  | { type: 'open-exit' }
  | { type: 'open-skip' }
  | { type: 'skip-exercise'; now: number }
  | { type: 'tick'; now: number }
  | { type: 'toggle-guide' }
  | { type: 'toggle-pause'; now: number };

const ExerciseSessionContext = createContext<ExerciseSessionContextValue | null>(null);

function isRecord(value: unknown): value is ApiRecord {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function readString(record: ApiRecord, keys: string[]) {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === 'string' && value.trim()) return value.trim();
  }
  return null;
}

function readNumber(record: ApiRecord, keys: string[]) {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === 'number' && Number.isFinite(value)) return value;
    if (typeof value === 'string' && value.trim() && Number.isFinite(Number(value))) {
      return Number(value);
    }
  }
  return null;
}

function getSessionId(session: ApiRecord) {
  return readString(session, ['exercise_session_id', 'session_id', 'id']);
}

function getStartedItemId(item: ApiRecord) {
  return readString(item, [
    'exercise_session_item_id',
    'session_item_id',
    'item_id',
    'id',
    'exercise_item_id',
  ]);
}

function findStartedItem(items: ApiRecord[], exercise: ExerciseItem, index: number) {
  return (
    items.find((item) => readString(item, ['exercise_item_id']) === exercise.id) ??
    items.find(
      (item) =>
        exercise.sequenceOrder !== null &&
        readNumber(item, ['sequence_order']) === exercise.sequenceOrder,
    ) ??
    items[index] ??
    null
  );
}

function normalizeExercises(
  routine: ExerciseRoutine,
  startedSession: StartedExerciseSession,
): ExerciseSessionExercise[] {
  const startedItems = startedSession.items.filter(isRecord);

  return routine.exercises.map((exercise, index) => {
    const startedItem = findStartedItem(startedItems, exercise, index);
    const sessionItemId = startedItem ? getStartedItemId(startedItem) : null;
    if (!sessionItemId) {
      throw new Error(`${exercise.name}의 세션 항목 정보를 확인할 수 없어요.`);
    }

    const isTimed =
      exercise.executionType === 'time_based' || exercise.targetDurationSeconds !== null;
    const targetSeconds = isTimed
      ? (exercise.targetDurationSeconds ??
        (exercise.durationMinutes === null ? null : Math.round(exercise.durationMinutes * 60)))
      : null;
    const targetRepetitions = isTimed ? null : exercise.repetitions;
    if (isTimed && (targetSeconds === null || targetSeconds <= 0)) {
      throw new Error(`${exercise.name}의 수행 시간 정보를 확인할 수 없어요.`);
    }
    if (!isTimed && (targetRepetitions === null || targetRepetitions <= 0)) {
      throw new Error(`${exercise.name}의 반복 횟수 정보를 확인할 수 없어요.`);
    }

    return {
      ...exercise,
      mode: isTimed ? 'timed' : 'reps',
      sessionItemId,
      targetRepetitions,
      targetSeconds,
      totalSets: Math.max(1, exercise.sets ?? 1),
    };
  });
}

function initialSetRemainingMs(exercise: ExerciseSessionExercise) {
  return exercise.mode === 'timed' ? (exercise.targetSeconds ?? 0) * 1000 : 0;
}

function buildResult(state: ExerciseSessionState, completed: boolean): ExerciseSessionResult {
  const exercise = state.exercises[state.currentExerciseIndex];
  const { completedSets, performedRepetitions } = completed
    ? {
        completedSets: exercise.totalSets,
        performedRepetitions: exercise.mode === 'reps' ? exercise.totalSets * (exercise.targetRepetitions ?? 0) : null,
      }
    : finishedProgress({ ...state, exercise });

  return {
    caloriesBurned: exercise.caloriesBurned,
    completed,
    completedSets,
    elapsedSeconds: Math.max(0, Math.floor(state.elapsedExerciseMs / 1000)),
    exerciseId: exercise.id,
    name: exercise.name,
    performedRepetitions,
    performedWeightKg: exercise.targetWeightKg,
    sessionItemId: exercise.sessionItemId,
    skipped: !completed,
  };
}

function startExerciseAt(
  state: ExerciseSessionState,
  index: number,
  now: number,
): ExerciseSessionState {
  const exercise = state.exercises[index];
  return {
    ...state,
    currentExerciseIndex: index,
    currentRep: 0,
    currentSet: 1,
    elapsedExerciseMs: 0,
    exitConfirmationVisible: false,
    lastTickAt: now,
    paused: false,
    phase: 'exercise',
    repAccumulatorMs: 0,
    restRemainingMs: 0,
    restTotalMs: 0,
    setRemainingMs: initialSetRemainingMs(exercise),
    skipConfirmationVisible: false,
  };
}

function reducer(state: ExerciseSessionState, action: ExerciseSessionAction): ExerciseSessionState {
  const exercise = state.exercises[state.currentExerciseIndex];

  switch (action.type) {
    case 'set-adjustment-pending':
      if (state.sessionId !== action.sessionId) return state;
      return {
        ...state,
        adjustmentPending: action.pending,
        lastTickAt: action.pending || state.paused ? null : action.now,
      };
    case 'apply-adjustment':
      if (state.sessionId !== action.sessionId) return state;
      return {
        ...state,
        exercises: mergeAdjustedExercises(
          state.exercises,
          state.currentExerciseIndex,
          action.adjustedItems,
        ),
      };
    case 'tick': {
      if (
        state.adjustmentPending ||
        state.paused ||
        state.exitConfirmationVisible ||
        state.skipConfirmationVisible ||
        (state.phase !== 'exercise' && state.phase !== 'rest')
      ) {
        return state.lastTickAt === null ? state : { ...state, lastTickAt: null };
      }
      if (state.lastTickAt === null) return { ...state, lastTickAt: action.now };
      const delta = Math.max(0, action.now - state.lastTickAt);
      if (state.phase === 'rest') {
        const nextState = {
          ...state,
          lastTickAt: action.now,
          restRemainingMs: Math.max(0, state.restRemainingMs - delta),
        };
        return nextState.restRemainingMs <= 0
          ? reducer(nextState, { now: action.now, type: 'finish-rest' })
          : nextState;
      }

      if (exercise.mode === 'timed') {
        const nextState = {
          ...state,
          elapsedExerciseMs: state.elapsedExerciseMs + delta,
          lastTickAt: action.now,
          setRemainingMs: Math.max(0, state.setRemainingMs - delta),
        };
        return nextState.setRemainingMs <= 0
          ? reducer(nextState, { now: action.now, type: 'complete-set' })
          : nextState;
      }

      const countInterval = COUNT_INTERVALS[state.countSpeed];
      const accumulated = state.repAccumulatorMs + delta;
      const increment = Math.floor(accumulated / countInterval);
      const targetRepetitions = exercise.targetRepetitions ?? 0;
      const currentRep = Math.min(targetRepetitions, state.currentRep + increment);
      const nextState = {
        ...state,
        currentRep,
        elapsedExerciseMs: state.elapsedExerciseMs + delta,
        lastTickAt: action.now,
        repAccumulatorMs: currentRep >= targetRepetitions ? 0 : accumulated % countInterval,
      };
      // 횟수 목표에 도달해도 화면 전환은 CTA의 complete-set 동작으로만 진행한다.
      return nextState;
    }
    case 'toggle-pause':
      if (state.phase !== 'exercise' && state.phase !== 'rest') return state;
      return {
        ...state,
        lastTickAt: state.paused ? action.now : null,
        paused: !state.paused,
      };
    case 'toggle-guide':
      return { ...state, guideEnabled: !state.guideEnabled };
    case 'cycle-speed':
      return {
        ...state,
        countSpeed:
          state.countSpeed === 'normal' ? 'fast' : state.countSpeed === 'fast' ? 'slow' : 'normal',
      };
    case 'complete-set': {
      if (state.phase !== 'exercise') return state;
      if (state.currentSet < exercise.totalSets) {
        const restMilliseconds = (exercise.restSeconds ?? DEFAULT_REST_SECONDS) * 1000;
        if (restMilliseconds <= 0) {
          return {
            ...state,
            currentRep: 0,
            currentSet: state.currentSet + 1,
            lastTickAt: action.now,
            repAccumulatorMs: 0,
            setRemainingMs: initialSetRemainingMs(exercise),
          };
        }
        return {
          ...state,
          lastTickAt: action.now,
          phase: 'rest',
          restRemainingMs: restMilliseconds,
          restTotalMs: restMilliseconds,
        };
      }

      // A saved routine records a finished move only from 1 recorded minute (back-end fc0bd14): until then it
      // goes on (a timed move keeps counting up) and the screen says so; skipping is always there.
      if (msToFirstMinute(Boolean(state.savedRoutine), state.elapsedExerciseMs) > 0) return { ...state, lastTickAt: action.now };
      return {
        ...state,
        lastTickAt: null,
        phase: 'exercise-completed',
        results: [...state.results, buildResult(state, true)],
      };
    }
    case 'finish-rest':
      if (state.phase !== 'rest') return state;
      return {
        ...state,
        currentRep: 0,
        currentSet: state.currentSet + 1,
        lastTickAt: action.now,
        phase: 'exercise',
        repAccumulatorMs: 0,
        restRemainingMs: 0,
        restTotalMs: 0,
        setRemainingMs: initialSetRemainingMs(exercise),
      };
    case 'add-rest':
      if (state.phase !== 'rest') return state;
      return {
        ...state,
        restRemainingMs: state.restRemainingMs + action.milliseconds,
        restTotalMs: state.restTotalMs + action.milliseconds,
      };
    case 'next-exercise':
      if (state.phase !== 'exercise-completed') return state;
      if (state.currentExerciseIndex >= state.exercises.length - 1) {
        return { ...state, lastTickAt: null, phase: 'all-completed' };
      }
      return startExerciseAt(state, state.currentExerciseIndex + 1, action.now);
    case 'open-skip':
      if (state.phase !== 'exercise' && state.phase !== 'rest') return state;
      return { ...state, lastTickAt: null, skipConfirmationVisible: true };
    case 'close-skip':
      return {
        ...state,
        lastTickAt: state.paused ? null : action.now,
        skipConfirmationVisible: false,
      };
    case 'skip-exercise': {
      const results = [...state.results, buildResult(state, false)];
      if (state.currentExerciseIndex < state.exercises.length - 1) {
        return startExerciseAt(
          { ...state, results, skipConfirmationVisible: false },
          state.currentExerciseIndex + 1,
          action.now,
        );
      }
      const completedCount = results.filter((result) => result.completed).length;
      return {
        ...state,
        lastTickAt: null,
        phase: completedCount === 0 ? 'all-skipped' : 'all-completed',
        results,
        skipConfirmationVisible: false,
      };
    }
    case 'open-exit':
      return { ...state, exitConfirmationVisible: true, lastTickAt: null };
    case 'close-exit':
      return {
        ...state,
        exitConfirmationVisible: false,
        lastTickAt:
          state.paused || (state.phase !== 'exercise' && state.phase !== 'rest')
            ? null
            : action.now,
      };
    default:
      return state;
  }
}

function summarizeSession(state: ExerciseSessionState | null): ExerciseSessionSummary {
  if (!state) {
    return {
      calories: null,
      completedCount: 0,
      durationMinutes: 0,
      skippedCount: 0,
      totalElapsedSeconds: 0,
    };
  }

  const completedResults = state.results.filter((result) => result.completed);
  const knownCalories = completedResults
    .map((result) => result.caloriesBurned)
    .filter((value): value is number => value !== null);
  const totalElapsedSeconds = state.results.reduce(
    (total, result) => total + result.elapsedSeconds,
    0,
  );

  return {
    calories:
      knownCalories.length === completedResults.length && knownCalories.length > 0
        ? knownCalories.reduce((total, value) => total + value, 0)
        : null,
    completedCount: completedResults.length,
    // the moves done only, as the server totals the session (a skipped move's time is not workout time)
    durationMinutes: Math.max(0, Math.round(completedResults.reduce((total, result) => total + result.elapsedSeconds, 0) / 60)),
    skippedCount: state.results.filter((result) => result.skipped).length,
    totalElapsedSeconds,
  };
}

export function ExerciseSessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<ExerciseSessionState | null>(null);
  const sessionRef = useRef<ExerciseSessionState | null>(null);
  const pendingWritesRef = useRef(new Set<Promise<void>>());
  const reportedResultsRef = useRef(new Set<string>());
  const completedSessionRef = useRef<{ sessionId: string; summary: ExerciseSessionSummary } | null>(
    null,
  );

  useLayoutEffect(() => {
    sessionRef.current = session;
  }, [session]);

  const dispatch = useCallback((action: ExerciseSessionAction) => {
    setSession((current) => (current ? reducer(current, action) : current));
  }, []);

  // The session id can be passed in, so a stop still saves after the screen cleared the session.
  const queueResult = useCallback((result: ExerciseSessionResult, sessionId = sessionRef.current?.sessionId) => {
    if (!sessionId || reportedResultsRef.current.has(result.exerciseId)) return;
    reportedResultsRef.current.add(result.exerciseId);

    let task: Promise<void>;
    task = recordExerciseItemResult(sessionId, result.sessionItemId, {
      completed: result.completed,
      completedSets: result.completedSets,
      durationMinutes: recordedMinutes(result.elapsedSeconds),
      performedRepetitions: result.performedRepetitions,
      performedWeightKg: result.performedWeightKg,
      skipReason: result.skipped ? result.skipReason ?? '사용자가 운동을 건너뜀' : null,
      skipped: result.skipped,
    })
      .then(() => undefined)
      .catch((error) => {
        reportedResultsRef.current.delete(result.exerciseId);
        throw error;
      })
      .finally(() => {
        pendingWritesRef.current.delete(task);
      });
    pendingWritesRef.current.add(task);
    void task.catch(() => undefined);
  }, []);

  const sessionResults = session?.results;
  useEffect(() => {
    if (!sessionResults) return;
    for (const result of sessionResults) queueResult(result);
  }, [queueResult, sessionResults]);

  const flushPendingResults = useCallback(async () => {
    const current = sessionRef.current;
    if (!current) return;
    for (const result of current.results) queueResult(result);
    await Promise.all([...pendingWritesRef.current]);
  }, [queueResult]);

  // Saves the current item as far as it got, then the stop (back-end 66a7cf6 ends only today's plan session).
  // Everything is read now, so tapping "운동 종료" right away does not cut it short.
  const recordSymptomStop = useCallback(async (report: SymptomStopReport) => {
    const current = sessionRef.current;
    if (!current) return;
    const { sessionId } = current;
    const exercise = current.exercises[current.currentExerciseIndex];
    const partial = exercise && (current.phase === 'exercise' || current.phase === 'rest')
      ? { ...buildResult(current, false), skipReason: SYMPTOM_STOP_REASON }
      : null;
    await runStopSequence({
      settleQueued: () => {
        for (const result of current.results) queueResult(result, sessionId);
        return [...pendingWritesRef.current];
      },
      queueCurrentItem: partial ? () => {
        queueResult(partial, sessionId);
        return [...pendingWritesRef.current];
      } : null,
      sendStop: () => recordExerciseDiscomfort(sessionId, { ...report, actionTaken: 'stop', exerciseItemId: exercise?.id ?? null }),
      log: logError,
    });
  }, [queueResult]);

  const retrySymptomStop = useCallback(async (report: SymptomStopReport) => {
    const current = sessionRef.current;
    if (!current) return;
    const { sessionId, savedRoutine } = current;
    const exercise = current.exercises[current.currentExerciseIndex];
    await retryStop(
      async () => {
        const latest = savedRoutine ? await getLatestSavedRoutineSession() : await getLatestExerciseSession();
        const row = (latest as { result?: { session?: { exercise_session_id?: unknown; status?: unknown } } | null }).result?.session;
        return row?.exercise_session_id === sessionId && typeof row.status === 'string' ? row.status : null;
      },
      () => recordExerciseDiscomfort(sessionId, { ...report, actionTaken: 'stop', exerciseItemId: exercise?.id ?? null }),
    );
  }, []);

  const timerRunning = Boolean(
    session &&
    !session.adjustmentPending &&
    !session.paused &&
    !session.exitConfirmationVisible &&
    !session.skipConfirmationVisible &&
    (session.phase === 'exercise' || session.phase === 'rest'),
  );

  useEffect(() => {
    if (!timerRunning) return undefined;

    const timer = setInterval(() => dispatch({ now: Date.now(), type: 'tick' }), 200);
    return () => clearInterval(timer);
  }, [dispatch, timerRunning]);

  const beginSession = useCallback(
    (routine: ExerciseRoutine, startedSession: StartedExerciseSession) => {
      const sessionId = getSessionId(startedSession.session);
      if (!sessionId) throw new Error('운동 세션 ID를 확인할 수 없어요.');
      const exercises = normalizeExercises(routine, startedSession);
      if (exercises.length === 0) throw new Error('수행할 운동이 없어요.');

      pendingWritesRef.current.clear();
      reportedResultsRef.current.clear();
      completedSessionRef.current = null;
      const now = Date.now();
      setSession({
        adjustmentPending: false,
        countSpeed: 'normal',
        currentExerciseIndex: 0,
        currentRep: 0,
        currentSet: 1,
        elapsedExerciseMs: 0,
        exercises,
        exitConfirmationVisible: false,
        guideEnabled: true,
        lastTickAt: now,
        paused: false,
        phase: 'exercise',
        repAccumulatorMs: 0,
        restRemainingMs: 0,
        restTotalMs: 0,
        results: [],
        savedRoutine: typeof startedSession.session.user_workout_routine_id === 'string' ? routine.title : null,
        sessionId,
        setRemainingMs: initialSetRemainingMs(exercises[0]),
        skipConfirmationVisible: false,
      });
    },
    [],
  );

  const [workoutPoints, setWorkoutPoints] = useState<WorkoutPoints>(null);

  const clearSession = useCallback(() => {
    setSession(null);
    setWorkoutPoints(null);
    pendingWritesRef.current.clear();
    reportedResultsRef.current.clear();
    completedSessionRef.current = null;
  }, []);

  useEffect(() => {
    let owner: string | null | undefined;
    const { data } = getSupabaseClient().auth.onAuthStateChange((_event, authSession) => {
      const next = authSession?.user.id ?? null;
      if (owner !== undefined && owner !== next) clearSession();
      owner = next;
    });
    return () => data.subscription.unsubscribe();
  }, [clearSession]);

  const completeSession = useCallback(async () => {
    const current = sessionRef.current;
    if (!current) throw new Error('진행 중인 운동 세션이 없어요.');
    if (completedSessionRef.current?.sessionId === current.sessionId) {
      return completedSessionRef.current.summary;
    }
    await flushPendingResults();
    await completeExerciseSession(current.sessionId);
    // Ask for the points only when the server's rule can be met; the completed session stays valid either way.
    // A saved routine never asks for the recommended workout's +5 (back-end fc0bd14).
    setWorkoutPoints(current.savedRoutine ? null : earnsWorkoutPoints(current.results)
      ? await awardTierActivity('recommended_workout_completed', current.sessionId).then(pointsOutcome, refusalOutcome)
      : 'not_awarded');
    const completedSummary = summarizeSession(current);
    completedSessionRef.current = { sessionId: current.sessionId, summary: completedSummary };
    return completedSummary;
  }, [flushPendingResults]);

  const currentExercise = session
    ? (session.exercises[session.currentExerciseIndex] ?? null)
    : null;
  const summary = useMemo(() => summarizeSession(session), [session]);

  const value = useMemo<ExerciseSessionContextValue>(
    () => ({
      addRestSeconds: (seconds) =>
        dispatch({ milliseconds: Math.max(0, seconds) * 1000, type: 'add-rest' }),
      applyAdjustedItems: (sessionId, adjustedItems) =>
        dispatch({ adjustedItems, sessionId, type: 'apply-adjustment' }),
      beginSession,
      clearSession,
      closeExitConfirmation: () => dispatch({ now: Date.now(), type: 'close-exit' }),
      closeSkipConfirmation: () => dispatch({ now: Date.now(), type: 'close-skip' }),
      completeCurrentSet: () => dispatch({ now: Date.now(), type: 'complete-set' }),
      completeSession,
      currentExercise,
      flushPendingResults,
      cycleCountSpeed: () => dispatch({ type: 'cycle-speed' }),
      goToNextExercise: () => dispatch({ now: Date.now(), type: 'next-exercise' }),
      openExitConfirmation: () => dispatch({ type: 'open-exit' }),
      openSkipConfirmation: () => dispatch({ type: 'open-skip' }),
      recordSymptomStop,
      retrySymptomStop,
      session,
      setAdjustmentPending: (sessionId, pending) =>
        dispatch({ now: Date.now(), pending, sessionId, type: 'set-adjustment-pending' }),
      skipRest: () => dispatch({ now: Date.now(), type: 'finish-rest' }),
      skipCurrentExercise: () => dispatch({ now: Date.now(), type: 'skip-exercise' }),
      summary,
      workoutPoints,
      toggleGuide: () => dispatch({ type: 'toggle-guide' }),
      togglePause: () => dispatch({ now: Date.now(), type: 'toggle-pause' }),
    }),
    [
      beginSession,
      clearSession,
      completeSession,
      currentExercise,
      dispatch,
      flushPendingResults,
      recordSymptomStop,
      retrySymptomStop,
      session,
      summary,
      workoutPoints,
    ],
  );

  return (
    <ExerciseSessionContext.Provider value={value}>{children}</ExerciseSessionContext.Provider>
  );
}

export function useExerciseSession() {
  const context = useContext(ExerciseSessionContext);
  if (!context) throw new Error('useExerciseSession must be used within ExerciseSessionProvider');
  return context;
}
