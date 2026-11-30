import { Pressable, ScrollView, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { Text, TextInput } from '@/src/components/common';
import { useAppTheme, useThemedStyles, type AppTheme } from '@/src/theme';

import { aForm } from './form';
import type { RunningCoordinate } from '@/src/api/running';

import { KindsBar, RoutePicture } from './RunParts';

export type RunTab = 'rec' | 'mine';
export interface RunCourseRow {
  key: string;
  name: string;
  detail: string;
  onPress: () => void;
}

// Renewal A's 러닝, before a run: a run I left is on top, then the place and the length to look for,
// and the list of courses for them (the ones found, or the ones I kept). Running without a course
// is the line at the foot. A view that only shows what it is given; app/exercise/running.tsx fills it.
export function RunReadyView({
  kinds,
  active,
  region,
  distance,
  distances,
  finding,
  message,
  tab,
  counts,
  rows,
  onBack,
  onRegion,
  onDistance,
  onFind,
  onTab,
  onFree,
  picked = 0,
  onPick,
  map,
}: {
  kinds: { label: string; selected?: boolean; onPress: () => void }[];
  // A run that was left unfinished: what it was and the way back into it.
  active: { detail: string; onResume: () => void } | null;
  region: string;
  distance: string;
  distances: readonly string[];
  finding: boolean;
  message: string;
  tab: RunTab;
  counts: { rec: number; mine: number };
  rows: RunCourseRow[];
  onBack: () => void;
  onRegion: (text: string) => void;
  onDistance: (value: string) => void;
  onFind: () => void;
  onTab: (tab: RunTab) => void;
  onFree: () => void;
  // a-running.html: the picked row's route on a map at the top of the list, and one big button that opens it
  picked?: number;
  onPick?: (index: number) => void;
  map?: { points: RunningCoordinate[]; tag: string } | null;
}) {
  const { colors } = useAppTheme();
  const styles = useThemedStyles(createStyles);
  const insets = useSafeAreaInsets();
  const empty = finding && tab === 'rec' ? '코스를 찾는 중…' : tab === 'mine' ? '저장한 코스가 없어요' : message || '아직 찾은 코스가 없어요';

  return (
    <View style={[styles.root, { paddingBottom: Math.max(12, insets.bottom), paddingTop: insets.top + 16 }]}>
      <KindsBar kinds={kinds} onBack={onBack} title="러닝" />
      {active ? (
        <Pressable accessibilityRole="button" onPress={active.onResume} style={({ pressed }) => [styles.keep, pressed && styles.keepPressed]}>
          <View style={styles.keepCopy}>
            <Text style={styles.words}>달리던 러닝이 있어요</Text>
            <Text style={styles.note}>{active.detail}</Text>
          </View>
          <Text style={styles.keepTag}>이어하기</Text>
        </Pressable>
      ) : null}
      <View style={styles.find}>
        <TextInput
          accessibilityLabel="달릴 지역"
          maxLength={120}
          onChangeText={onRegion}
          onSubmitEditing={onFind}
          placeholder="지역 (예: 잠실, 마포구, 부산)"
          placeholderTextColor={colors.textSecondary}
          returnKeyType="search"
          style={styles.field}
          value={region}
        />
        <Pressable
          accessibilityRole="button"
          accessibilityState={{ disabled: finding }}
          disabled={finding}
          onPress={onFind}
          style={({ pressed }) => [styles.go, finding && styles.off, pressed && styles.goPressed]}
        >
          <Text style={[styles.words, styles.onText]}>찾기</Text>
        </Pressable>
      </View>
      <View style={styles.segRow}>
        {distances.map((option) => (
          <Pressable
            key={option}
            accessibilityRole="radio"
            accessibilityState={{ checked: distance === option }}
            onPress={() => onDistance(option)}
            style={[styles.seg, distance === option && styles.segOn]}
          >
            <Text style={[styles.segText, distance === option && styles.onText]}>{option}</Text>
          </Pressable>
        ))}
      </View>

      <View style={styles.list}>
        {map && map.points.length >= 2 && rows.length > 0 && !(finding && tab === 'rec') ? (
          <View>
            <RoutePicture label={`${rows[picked]?.name ?? '코스'} 경로`} points={map.points} style={styles.map} />
            <Text style={styles.mapTag}>{map.tag}</Text>
          </View>
        ) : null}
        <View style={styles.tabs}>
          {(
            [
              ['rec', `추천${finding ? '' : ` ${counts.rec}`}`],
              ['mine', `저장 ${counts.mine}`],
            ] as const
          ).map(([value, label]) => (
            <Pressable hitSlop={{ bottom: 6, top: 6 }}
              key={value}
              accessibilityRole="button"
              accessibilityState={{ selected: tab === value }}
              onPress={() => onTab(value)}
              style={[styles.mini, tab === value && styles.on]}
            >
              <Text style={[styles.miniText, tab === value && styles.onText]}>{label}</Text>
            </Pressable>
          ))}
        </View>
        {rows.length > 0 && !(finding && tab === 'rec') ? (
          <ScrollView contentContainerStyle={styles.rows} showsVerticalScrollIndicator={false}>
            {rows.map((row, index) => (
              <Pressable
                accessibilityLabel={onPick ? `${row.name} 고르기` : `${row.name} 코스 보기`}
                accessibilityRole="button"
                accessibilityState={onPick ? { selected: index === picked } : undefined}
                key={row.key}
                onPress={onPick ? () => onPick(index) : row.onPress}
                style={({ pressed }) => [styles.row, onPick && index === picked && styles.rowOn, pressed && styles.rowPressed]}
              >
                <Text style={styles.no}>{index + 1}</Text>
                <View style={styles.rowCopy}>
                  <Text numberOfLines={1} style={styles.words}>
                    {row.name}
                  </Text>
                  <Text numberOfLines={1} style={styles.note}>
                    {row.detail}
                  </Text>
                </View>
              </Pressable>
            ))}
          </ScrollView>
        ) : (
          <View style={styles.none}>
            <Text style={[styles.note, styles.center]}>{empty}</Text>
          </View>
        )}
      </View>
      {/* With rows shown, what a search said (nothing found, or why it failed) still has to be read. */}
      {message && rows.length > 0 && tab === 'rec' ? <Text style={[styles.note, styles.center]}>{message}</Text> : null}

      {onPick && rows[picked] && !(finding && tab === 'rec') ? (
        <Pressable accessibilityRole="button" onPress={rows[picked].onPress} style={({ pressed }) => [styles.bigGo, pressed && styles.goPressed]}>
          <Text style={styles.bigGoText}>이 코스로 달리기</Text>
        </Pressable>
      ) : null}
      <Pressable accessibilityRole="button" hitSlop={14} onPress={onFree} style={styles.free}>
        <Text style={styles.link}>코스 없이 달리기</Text>
      </Pressable>
    </View>
  );
}

function createStyles({ colors }: AppTheme) {
  const a = aForm(colors);
  return {
    root: { alignSelf: 'center', backgroundColor: colors.background, flex: 1, maxWidth: 480, paddingHorizontal: 16, width: '100%' },
    words: { ...a.p15, color: colors.ink },
    note: a.note,
    center: { textAlign: 'center' },
    onText: a.onText,
    keep: { ...a.card, alignItems: 'center', flexDirection: 'row', gap: 10, marginTop: 14, paddingLeft: 14, paddingRight: 12, paddingVertical: 10 },
    keepPressed: { backgroundColor: colors.primaryLight },
    keepCopy: { flex: 1, gap: 2, minWidth: 0 },
    keepTag: {
      ...a.p12,
      backgroundColor: colors.primary,
      borderColor: colors.ink,
      borderRadius: 10,
      borderWidth: 2,
      color: colors.onPrimary,
      overflow: 'hidden',
      paddingHorizontal: 10,
      paddingVertical: 6,
    },
    find: { flexDirection: 'row', gap: 8, marginTop: 14, paddingBottom: 4 },
    field: { ...a.field, ...a.input, flex: 1, height: 46, minWidth: 0 },
    go: { ...a.go, height: 46, paddingHorizontal: 16 },
    goPressed: a.goPressed,
    off: { opacity: 0.4 },
    segRow: { flexDirection: 'row', gap: 6, marginTop: 8, paddingBottom: 4 },
    seg: a.seg,
    segOn: a.segOn,
    segText: a.segText,
    // The list takes the height that is left, and scrolls inside itself.
    // as tall as its rows (a short list no longer leaves an empty box down to the foot), scrolling once they fill the screen
    list: { ...a.card, flexGrow: 0, flexShrink: 1, marginBottom: 6, marginTop: 12, minHeight: 150, overflow: 'hidden' },
    tabs: { flexDirection: 'row', gap: 6, paddingBottom: 3, paddingHorizontal: 12, paddingTop: 10 },
    mini: a.mini,
    miniText: a.miniText,
    on: a.on,
    rows: { paddingBottom: 6, paddingHorizontal: 6, paddingTop: 4 },
    row: { alignItems: 'center', borderColor: 'transparent', borderRadius: 14, borderWidth: 2, flexDirection: 'row', gap: 12, minHeight: 64, paddingHorizontal: 6 },
    rowPressed: { backgroundColor: colors.primaryLight, borderColor: colors.ink },
    no: {
      ...a.p12,
      backgroundColor: colors.primaryLight,
      borderColor: colors.ink,
      borderRadius: 11,
      borderWidth: 2,
      color: colors.ink,
      height: 36,
      lineHeight: 32,
      overflow: 'hidden',
      textAlign: 'center',
      width: 36,
    },
    rowCopy: { flex: 1, gap: 2, minWidth: 0 },
    none: { alignItems: 'center', flex: 1, justifyContent: 'center', padding: 16 },
    free: { alignItems: 'center', height: 44, justifyContent: 'center' },
    map: { borderBottomColor: colors.ink, borderBottomWidth: 2, borderRadius: 0, height: 200 },
    mapTag: { ...a.p12, backgroundColor: colors.surface, borderColor: colors.ink, borderRadius: 999, borderWidth: 2, color: colors.ink, left: 10, overflow: 'hidden', paddingHorizontal: 10, paddingVertical: 5, position: 'absolute', top: 10 },
    rowOn: { backgroundColor: colors.primaryLight, borderColor: colors.ink },
    bigGo: { ...a.go, marginTop: 4 },
    bigGoText: a.goText,
    link: a.link,
  } as const;
}
