import { Pressable, ScrollView, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import type { RunningCoordinate } from '@/src/api/running';
import type { HeadlinePart } from '@/src/components/b/Headline';
import { Text, TextInput } from '@/src/components/common';
import { fontFamilies, useAppTheme, useThemedStyles, type AppTheme } from '@/src/theme';

import { aForm } from './form';
import { KindsBar, RoutePicture, type RunCondition } from './RunParts';

export type RunTab = 'rec' | 'mine';
export interface RunCourseRow {
  key: string;
  name: string;
  detail: string;
  onPress: () => void;
}

// 러닝 before a run, as b-running.html: the kind pill and the big headline of what the app picked (the first
// official course found for the place and length I ran last time, looked for again on opening), how I feel,
// the picked course on its map with the one main button, and the other courses and the search behind
// "다른 코스 보기". With no place yet, the search is the screen. app/exercise/running.tsx fills it.
export function RunReadyView({
  kinds,
  headline,
  line,
  condition,
  onCondition,
  pick,
  listOpen,
  onList,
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
}: {
  kinds: { label: string; selected?: boolean; onPress: () => void }[];
  headline: HeadlinePart[][];
  line: string;
  condition: RunCondition;
  onCondition: (value: RunCondition) => void;
  pick: { name: string; facts: string; points: RunningCoordinate[]; tag: string; onGo: () => void } | null;
  listOpen: boolean;
  onList: () => void;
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
}) {
  const { colors } = useAppTheme();
  const styles = useThemedStyles(createStyles);
  const insets = useSafeAreaInsets();
  const empty = finding && tab === 'rec' ? '코스를 찾는 중…' : tab === 'mine' ? '저장한 코스가 없어요' : message || '아직 찾은 코스가 없어요';
  const showSearch = !pick || listOpen;

  return (
    <ScrollView
      contentContainerStyle={[styles.content, { paddingBottom: Math.max(16, insets.bottom) + 12, paddingTop: insets.top + 16 }]}
      keyboardShouldPersistTaps="handled"
      showsVerticalScrollIndicator={false}
      style={styles.root}
    >
      <KindsBar headline={headline} kinds={kinds} onBack={onBack} title="러닝" />
      <Text style={styles.line}>{line}</Text>
      {active ? (
        <Pressable accessibilityRole="button" onPress={active.onResume} style={({ pressed }) => [styles.keep, pressed && styles.keepPressed]}>
          <View style={styles.keepCopy}>
            <Text style={styles.words}>달리던 러닝이 있어요</Text>
            <Text style={styles.note}>{active.detail}</Text>
          </View>
          <Text style={styles.keepTag}>이어하기</Text>
        </Pressable>
      ) : null}

      <View style={styles.feel}>
        <Text style={styles.feelAsk}>오늘 컨디션은 어때요?</Text>
        <View accessibilityRole="radiogroup" style={styles.segRow}>
          {FEELS.map(([value, label]) => (
            <Pressable hitSlop={{ bottom: 3, top: 3 }} key={value} accessibilityRole="radio" accessibilityState={{ checked: condition === value }} onPress={() => onCondition(value)} style={[styles.seg, condition === value && styles.segOn]}>
              <Text style={[styles.segText, condition === value && styles.onText]}>{label}</Text>
            </Pressable>
          ))}
        </View>
      </View>

      {pick ? (
        <View style={styles.pick}>
          {pick.points.length >= 2 ? (
            <View>
              <RoutePicture label={`${pick.name} 경로`} points={pick.points} style={styles.map} />
              <Text style={styles.mapTag}>{pick.tag}</Text>
            </View>
          ) : null}
          <View style={styles.pickBody}>
            <Text numberOfLines={2} style={styles.pickName}>{pick.name}</Text>
            <Text style={styles.pickFacts}>{pick.facts}</Text>
            <Pressable accessibilityRole="button" onPress={pick.onGo} style={({ pressed }) => [styles.bigGo, pressed && styles.goPressed]}>
              <Text style={styles.bigGoText}>이 코스로 달리기</Text>
            </Pressable>
            <View style={styles.links}>
              <Pressable accessibilityRole="button" accessibilityState={{ expanded: listOpen }} hitSlop={12} onPress={onList}>
                <Text style={styles.link}>{listOpen ? '다른 코스 닫기' : '다른 코스 보기'}</Text>
              </Pressable>
              <Pressable accessibilityRole="button" hitSlop={12} onPress={onFree}>
                <Text style={styles.link}>코스 없이 달리기</Text>
              </Pressable>
            </View>
          </View>
        </View>
      ) : null}

      {showSearch ? (
        <>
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
              <Pressable hitSlop={{ bottom: 3, top: 3 }}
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
            <View style={styles.tabs}>
              {(
                [
                  ['rec', `추천${finding ? '' : ` ${counts.rec}`}`],
                  ['mine', `저장 ${counts.mine}`],
                ] as const
              ).map(([value, label]) => (
                <Pressable hitSlop={{ bottom: 4, top: 4 }}
                  key={value}
                  accessibilityRole="button"
                  accessibilityState={{ selected: tab === value }}
                  onPress={() => onTab(value)}
                  style={styles.mini}
                >
                  <Text style={[styles.miniText, tab === value && styles.tabOn]}>{label}</Text>
                </Pressable>
              ))}
            </View>
            {rows.length > 0 && !(finding && tab === 'rec') ? (
              <View style={styles.rows}>
                {rows.map((row, index) => (
                  <Pressable
                    accessibilityLabel={`${row.name} 코스 보기`}
                    accessibilityRole="button"
                    key={row.key}
                    onPress={row.onPress}
                    style={({ pressed }) => [styles.row, index === 0 && styles.rowFirst, pressed && styles.rowPressed]}
                  >
                    <Text style={styles.no}>{index + 1}</Text>
                    <View style={styles.rowCopy}>
                      <Text numberOfLines={1} style={styles.words}>{row.name}</Text>
                      <Text numberOfLines={1} style={styles.note}>{row.detail}</Text>
                    </View>
                  </Pressable>
                ))}
              </View>
            ) : (
              <View style={styles.none}>
                <Text style={[styles.note, styles.center]}>{empty}</Text>
              </View>
            )}
          </View>
          {/* With rows shown, what a search said (nothing found, or why it failed) still has to be read. */}
          {message && rows.length > 0 && tab === 'rec' ? <Text style={[styles.note, styles.center]}>{message}</Text> : null}
          {pick ? null : (
            <Pressable accessibilityRole="button" hitSlop={14} onPress={onFree} style={styles.free}>
              <Text style={styles.link}>코스 없이 달리기</Text>
            </Pressable>
          )}
        </>
      ) : null}
    </ScrollView>
  );
}

const FEELS: [RunCondition, string][] = [['good', '좋아요'], ['normal', '보통'], ['tired', '피곤해요']];

function createStyles({ colors }: AppTheme) {
  const a = aForm(colors);
  return {
    root: { backgroundColor: colors.background, flex: 1 },
    content: { alignSelf: 'center', gap: 14, maxWidth: 480, paddingHorizontal: 24, width: '100%' },
    line: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardBold, fontSize: 16, lineHeight: 23, marginTop: -4 },
    feel: { gap: 8 },
    feelAsk: { color: colors.textSecondary, fontSize: 14, lineHeight: 20, paddingLeft: 4 },
    pick: { backgroundColor: colors.surface, borderRadius: 28, overflow: 'hidden' },
    map: { borderRadius: 0, height: 210 },
    mapTag: { ...a.p12, backgroundColor: colors.surface, borderRadius: 999, color: colors.textPrimary, fontFamily: fontFamilies.pretendardBold, left: 12, overflow: 'hidden', paddingHorizontal: 12, paddingVertical: 7, position: 'absolute', top: 12 },
    pickBody: { gap: 6, paddingBottom: 14, paddingHorizontal: 20, paddingTop: 18 },
    pickName: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardExtraBold, fontSize: 24, lineHeight: 32 },
    pickFacts: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardBold, fontSize: 14, lineHeight: 20 },
    bigGo: { ...a.go, height: 56, marginTop: 12 },
    bigGoText: a.goText,
    links: { flexDirection: 'row', gap: 28, justifyContent: 'center', paddingVertical: 12 },
    words: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardBold, fontSize: 14, lineHeight: 19 },
    note: { ...a.note, fontFamily: fontFamilies.pretendardRegular },
    center: { textAlign: 'center' },
    onText: a.onText,
    keep: { ...a.card, alignItems: 'center', borderRadius: 999, flexDirection: 'row', gap: 10, paddingLeft: 20, paddingRight: 12, paddingVertical: 12 },
    keepPressed: { opacity: 0.85 },
    keepCopy: { flex: 1, gap: 2, minWidth: 0 },
    keepTag: {
      ...a.p12,
      backgroundColor: colors.primary,
      borderRadius: 999,
      color: colors.onPrimary,
      fontFamily: fontFamilies.pretendardBold,
      overflow: 'hidden',
      paddingHorizontal: 10,
      paddingVertical: 6,
    },
    find: { flexDirection: 'row', gap: 8 },
    field: { ...a.field, ...a.input, backgroundColor: colors.surface, borderRadius: 999, flex: 1, height: 46, minWidth: 0, paddingHorizontal: 18 },
    go: { ...a.go, height: 46, paddingHorizontal: 18 },
    goPressed: a.goPressed,
    off: { opacity: 0.4 },
    segRow: { backgroundColor: colors.surface, borderRadius: 999, flexDirection: 'row', padding: 4 },
    seg: { alignItems: 'center', borderRadius: 999, flex: 1, height: 38, justifyContent: 'center' },
    segOn: a.on,
    segText: { color: colors.textSecondary, fontFamily: fontFamilies.pretendardBold, fontSize: 14, lineHeight: 20 },
    // The list takes the height that is left, and scrolls inside itself.
    // as tall as its rows (a short list no longer leaves an empty box down to the foot), scrolling once they fill the screen
    list: { ...a.card, minHeight: 150, overflow: 'hidden' },
    // the two lists as words, the open one bold
    tabs: { flexDirection: 'row', gap: 16, paddingHorizontal: 20, paddingTop: 12 },
    mini: { justifyContent: 'center', minHeight: 36 },
    miniText: { color: colors.textSecondary, fontFamily: fontFamilies.pretendardMedium, fontSize: 14, lineHeight: 20 },
    tabOn: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardExtraBold },
    rows: { paddingBottom: 6, paddingHorizontal: 20 },
    row: { alignItems: 'center', borderTopColor: colors.border, borderTopWidth: 1, flexDirection: 'row', gap: 12, minHeight: 64 },
    rowFirst: { borderTopWidth: 0 },
    rowPressed: { opacity: 0.7 },
    no: {
      ...a.p12,
      backgroundColor: colors.surfaceMuted,
      borderRadius: 18,
      color: colors.textPrimary,
      fontFamily: fontFamilies.pretendardExtraBold,
      height: 36,
      lineHeight: 36,
      overflow: 'hidden',
      textAlign: 'center',
      width: 36,
    },
    rowCopy: { flex: 1, gap: 2, minWidth: 0 },
    none: { alignItems: 'center', flex: 1, justifyContent: 'center', padding: 16 },
    free: { alignItems: 'center', height: 44, justifyContent: 'center' },
    link: a.link,
  } as const;
}
