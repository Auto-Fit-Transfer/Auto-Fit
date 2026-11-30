import { useCallback, useEffect, useRef, useState } from 'react';
import { AccessibilityInfo, Animated, Easing, Pressable, ScrollView, View, type LayoutChangeEvent, type NativeScrollEvent, type NativeSyntheticEvent } from 'react-native';
import Svg, { Circle, Defs, LinearGradient, Path, Stop } from 'react-native-svg';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import BackIcon from '@/assets/icons/ui/caret-left.svg';
import CaretRightIcon from '@/assets/icons/ui/caret-right.svg';
import type { ReportTrend } from '@/src/components/a/ReportViews';
import { AppBottomSheet, Text } from '@/src/components/common';
import type { BodyGender, BodyPart } from '@/src/features/b/bodyParts';
import { PART_NAMES, type Part, type WeekCount } from '@/src/features/a/weekReport';
import type { TierLook } from '@/src/features/tier/tierLook';
import { fontFamilies, useAppTheme, useThemedStyles, type AppTheme } from '@/src/theme';

import { WeekBodyMap } from './BodyModel';
import { Headline, type HeadlinePart } from './Headline';

// Renewal B's report, as designed (renewal-prototype/report.html, brought back 11/30 at the user's word: "설계와 달라진 부분 전부"):
// the week's headline and the door to the record; then story cards that each move once as they come into view —
// what went well (the muscle model: the band passes down and the week's parts colour in, a tag a part), the one thing
// that fell short (the bar fills, the days drop in), the one thing to do next (the lilac card: the app's suggestion),
// the points the week brought (the black card counts up, the tier bar fills), the slow numbers (the line draws itself
// and the lilac fades in under it), and a bar to ask about the week. Every number comes from the week the report
// screen counted (weekReport.ts) and the server; nothing is said that the server did not give.
export interface ReportViewProps {
  count: WeekCount;
  trend: ReportTrend;
  tier: TierLook | null;
  gender: BodyGender;
  points: { week: number; days: number } | null; // the server's points this week (/api/tier/progress week_points)
  onBack: () => void;
  onHistory: () => void; // 운동 기록
  onGo: (tab: 'diet' | 'exercise') => void;
  onRecords: () => void; // every measurement, on its own screen
  onUpload: () => void;
  onTier: () => void;
  onAsk: (question: string | null) => void; // null: 물어보기 with nothing typed yet
}

// Worded as the AI's supported score questions (ai contract 1.5), answered from the score itself.
const ASKS = ['지난주보다 좋아졌어?', '다음 주에는 무엇부터 개선해야 해?'];
const MAP_PARTS: Record<BodyPart, Exclude<Part, 'full'>> = { upper: 'up', core: 'core', lower: 'low' };
const won = (value: number) => Math.round(value).toLocaleString('ko-KR');
const signed = (value: number, digits = 0) => `${value > 0 ? '+' : value < 0 ? '−' : ''}${Math.abs(value).toFixed(digits)}`;

// A card moves once, when most of it has come into view (report.html: IntersectionObserver at 35%).
function useSeen() {
  const [seen, setSeen] = useState<Record<string, boolean>>({});
  const tops = useRef<Record<string, number>>({});
  const view = useRef({ y: 0, height: 0 });
  const check = useCallback(() => {
    const bottom = view.current.y + view.current.height * 0.8;
    const fresh = Object.entries(tops.current).filter(([key, top]) => top < bottom).map(([key]) => key);
    if (fresh.length) setSeen((current) => (fresh.every((key) => current[key]) ? current : { ...current, ...Object.fromEntries(fresh.map((key) => [key, true])) }));
  }, []);
  const place = (key: string) => (event: LayoutChangeEvent) => { tops.current[key] = event.nativeEvent.layout.y + 60; check(); };
  const onScroll = (event: NativeSyntheticEvent<NativeScrollEvent>) => { view.current.y = event.nativeEvent.contentOffset.y; check(); };
  const onLayout = (event: LayoutChangeEvent) => { view.current.height = event.nativeEvent.layout.height; check(); };
  return { seen, place, onScroll, onLayout };
}

// 0 → 1 once `on` turns true (or at once when motion is reduced).
function useOnce(on: boolean, duration: number, delay = 0) {
  const [value] = useState(() => new Animated.Value(0));
  useEffect(() => {
    if (!on) return;
    let cancelled = false;
    void AccessibilityInfo.isReduceMotionEnabled().then((still) => {
      if (cancelled) return;
      if (still) value.setValue(1);
      else Animated.timing(value, { delay, duration, easing: Easing.bezier(0.2, 0.8, 0.2, 1), toValue: 1, useNativeDriver: false }).start();
    });
    return () => { cancelled = true; };
  }, [delay, duration, on, value]);
  return value;
}

export function ReportView({ count, trend, tier, gender, points, onBack, onHistory, onGo, onRecords, onUpload, onTier, onAsk }: ReportViewProps) {
  const { colors } = useAppTheme();
  const styles = useThemedStyles(createStyles);
  const insets = useSafeAreaInsets();
  const { seen, place, onScroll, onLayout } = useSeen();
  const [part, setPart] = useState<BodyPart | null>(null);
  const [asking, setAsking] = useState(false);

  const minutes = count.days.reduce((sum, day) => sum + (day.minutes ?? 0), 0);
  const headline: HeadlinePart[][] = count.workoutDays
    ? [[{ text: '이번 주는' }], [{ text: `${count.workoutDays}일`, mark: true }, { text: ' 운동했어요' }]]
    : [[{ text: '이번 주는' }], [{ text: '아직 운동 전이에요' }]];
  const done = count.story.find((row) => row.kind === 'done');
  const next = count.story.find((row) => row.kind === 'next');
  const short = count.protein && count.protein.average < count.protein.goal ? count.protein : null;
  const judged = count.days.filter((day) => day.state === 'past' && day.kcal && day.kcalGoal);
  const weights = trend.weight;
  const newest = weights[weights.length - 1];
  const weightChange = weights.length > 1 ? newest.kg - weights[0].kg : null;
  // a whole-body move counts for each of the three parts on the model
  const times = Object.fromEntries((Object.keys(MAP_PARTS) as BodyPart[]).map((key) => [key, count.parts[MAP_PARTS[key]].times + count.parts.full.times])) as Record<BodyPart, number>;
  const opened = part ? count.parts[MAP_PARTS[part]] : null;

  const bar = useOnce(Boolean(seen.short), 1000, 200);
  const dots = useOnce(Boolean(seen.short), 700, 150);
  const reward = useOnce(Boolean(seen.reward), 900);
  const tierBar = useOnce(Boolean(seen.reward), 1100, 300);
  const [shownPoints, setShownPoints] = useState(0);
  useEffect(() => {
    if (!points) return;
    const id = reward.addListener(({ value }) => setShownPoints(Math.round(points.week * (1 - Math.pow(1 - value, 3)))));
    return () => reward.removeListener(id);
  }, [points, reward]);

  return (
    <View style={styles.root}>
      <ScrollView
        contentContainerStyle={[styles.content, { paddingTop: insets.top + 12, paddingBottom: insets.bottom + 32 }]}
        onLayout={onLayout}
        onScroll={onScroll}
        scrollEventThrottle={32}
        showsVerticalScrollIndicator={false}
      >
        <View style={styles.top}>
          <Pressable accessibilityLabel="뒤로" accessibilityRole="button" hitSlop={10} onPress={onBack} style={styles.back}>
            <BackIcon color={colors.textPrimary} height={22} width={22} />
          </Pressable>
          <Text style={styles.topTitle}>리포트</Text>
          <View style={styles.week}>
            <Text style={styles.weekText}>이번 주</Text>
          </View>
        </View>

        <View style={styles.hero}>
          <Headline lines={headline} />
          <Text style={styles.line}>{count.say}</Text>
        </View>

        {/* the door to the record, as large as what it opens */}
        <Pressable accessibilityRole="button" onPress={onHistory} style={styles.door}>
          <Text style={styles.doorText}>운동 기록</Text>
          <Text style={styles.doorFacts}>
            {count.workoutDays ? `${count.workoutDays}일${minutes ? ` · ${won(minutes)}분` : ''}` : '아직 없어요'}
          </Text>
          <CaretRightIcon color={colors.textSecondary} height={16} width={16} />
        </Pressable>

        {done ? (
          <View style={[styles.card, styles.mapCard]}>
            <View style={styles.cardHead}>
              <Text style={styles.label}>잘한 것</Text>
              <Text style={styles.big}>{done.title}</Text>
            </View>
            <WeekBodyMap gender={gender} onPart={setPart} times={times} />
          </View>
        ) : null}

        {short || count.kept ? (
          <View onLayout={place('short')} style={styles.card}>
            <Text style={styles.label}>{short ? '아쉬운 것 하나' : '식단'}</Text>
            {short ? (
              <>
                <Text style={styles.big}>단백질이 조금 모자랐어요</Text>
                <View style={styles.pnum}>
                  <Text style={styles.small}>하루 평균 <Text style={styles.pnumBig}>{short.average}g</Text></Text>
                  <Text style={styles.small}>목표 {short.goal}g</Text>
                </View>
                <View style={styles.pbar}>
                  <Animated.View style={[styles.pbarFill, { width: bar.interpolate({ inputRange: [0, 1], outputRange: ['0%', `${Math.min(100, (short.average / short.goal) * 100)}%`] }) }]} />
                </View>
              </>
            ) : null}
            <View style={styles.tipline}>
              <Text style={[styles.body, styles.tipText]}>
                {short ? `하루 ${short.goal - short.average}g만 더 채우면 돼요.` : '이번 주 식단을 한눈에 봐요.'}
              </Text>
              <Pressable accessibilityRole="button" onPress={() => onGo('diet')} style={styles.mini}>
                <Text style={styles.miniText}>식단 보기</Text>
              </Pressable>
            </View>
            {count.kept ? (
              <View style={styles.dotsBox}>
                <View style={styles.pnum}>
                  <Text style={styles.small}>목표 안에서 먹은 날</Text>
                  <Text style={styles.small}><Text style={styles.keptNum}>{count.kept.days}일</Text> · 기록을 마친 {count.kept.of}일 중</Text>
                </View>
                <View style={styles.days}>
                  {count.days.map((day, index) => {
                    const known = judged.includes(day);
                    const over = known && (day.kcal ?? 0) > (day.kcalGoal ?? 0);
                    const today = day.state === 'today';
                    const shown = dots.interpolate({ inputRange: [Math.min(index, 4) * 0.12, Math.min(index, 4) * 0.12 + 0.5], outputRange: [0, 1], extrapolate: 'clamp' });
                    return (
                      <View key={day.key} style={styles.dayCol}>
                        <Animated.View
                          style={[
                            styles.day,
                            known ? (over ? styles.dayOver : styles.dayKept) : today ? styles.dayNow : styles.dayYet,
                            { opacity: shown, transform: [{ scale: shown.interpolate({ inputRange: [0, 1], outputRange: [0.6, 1] }) }] },
                          ]}
                        >
                          <Text style={[styles.dayText, known && !over ? styles.dayKeptText : !known && !today ? styles.dayYetText : null]}>{day.label}</Text>
                        </Animated.View>
                        <Text style={styles.dayNote}>{over ? '넘음' : today ? '오늘' : ''}</Text>
                      </View>
                    );
                  })}
                </View>
              </View>
            ) : null}
          </View>
        ) : null}

        {next ? (
          <View style={[styles.card, styles.next]}>
            <Text style={[styles.label, styles.nextInk]}>다음 한 가지</Text>
            <Text style={[styles.big, styles.nextInk]}>{next.title}</Text>
            <Text style={[styles.body, styles.nextInk]}>{next.note}</Text>
            {next.go ? (
              <Pressable accessibilityRole="button" onPress={() => onGo(next.go ?? 'exercise')} style={styles.go}>
                <Text style={styles.goText}>{next.go === 'diet' ? '식단으로' : '운동하러 가기'}</Text>
              </Pressable>
            ) : null}
          </View>
        ) : null}

        {tier ? (
          <Pressable accessibilityRole="button" onLayout={place('reward')} onPress={onTier} style={[styles.card, styles.reward]}>
            <Text style={[styles.label, styles.onAiMuted]}>이번 주에 모은 점수</Text>
            {points ? <Text style={styles.pts}>+{won(seen.reward ? shownPoints : 0)}점</Text> : null}
            <View style={styles.tierRow}>
              <View style={styles.tierPill}>
                <Text style={styles.tierPillText}>{tier.name} {tier.stars}</Text>
              </View>
              <Text style={styles.tierLeft}>{tier.next === '가장 높은 티어' ? tier.next : `${tier.left} 남음`}</Text>
            </View>
            <View style={styles.tbar}>
              <Animated.View style={[styles.tbarFill, { width: tierBar.interpolate({ inputRange: [0, 1], outputRange: ['0%', `${tier.ratio}%`] }) }]} />
            </View>
            {points && points.days ? <Text style={styles.from}>이번 주 {points.days}일 동안 모았어요</Text> : null}
          </Pressable>
        ) : null}

        <View onLayout={place('slow')} style={styles.card}>
          <Text style={styles.label}>천천히 바뀌는 것 · 최근 기록</Text>
          {newest ? (
            <Pressable accessibilityRole="button" onPress={onRecords} style={styles.chg}>
              <View style={styles.chgText}>
                <Text style={styles.small}>체중</Text>
                <Text style={styles.chgValue}>{newest.kg.toFixed(1)}<Text style={styles.chgUnit}>kg</Text></Text>
                {weightChange !== null ? <Text style={styles.small}>{weights.length}번 재는 동안 {signed(weightChange, 1)}kg</Text> : null}
              </View>
              <AreaLine on={Boolean(seen.slow)} values={weights.map((row) => row.kg)} />
            </Pressable>
          ) : (
            <Pressable accessibilityRole="button" onPress={onUpload} style={styles.mini}>
              <Text style={styles.miniText}>인바디 · 검진표 올리기</Text>
            </Pressable>
          )}
          {trend.score ? (
            <View style={[styles.chg, styles.divided]}>
              <View style={styles.chgText}>
                <Text style={styles.small}>건강 점수</Text>
                <Text style={styles.chgValue}>{trend.score.value}<Text style={styles.chgUnit}>점</Text></Text>
                {trend.score.change !== null ? <Text style={styles.small}>지난주보다 {signed(trend.score.change)}점</Text> : null}
              </View>
              {trend.score.change !== null ? <AreaLine on={Boolean(seen.slow)} values={[trend.score.value - trend.score.change, trend.score.value]} /> : null}
            </View>
          ) : null}
        </View>

        <Pressable accessibilityLabel="리포트에 대해 물어보기" accessibilityRole="button" onPress={() => setAsking(true)} style={styles.askbar}>
          <Text style={styles.askbarText}>이번 주에 대해 물어보세요</Text>
          <View style={styles.mic}>
            <Svg fill="none" height={20} stroke={colors.lilacInk} strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} viewBox="0 0 24 24" width={20}>
              <Path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z" />
              <Path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3" />
            </Svg>
          </View>
        </Pressable>
      </ScrollView>

      <AppBottomSheet onClose={() => setPart(null)} title={part ? `${PART_NAMES[MAP_PARTS[part]]} 이번 주` : ''} visible={Boolean(part)}>
        {opened ? (
          <View style={styles.sheetBody}>
            {Object.entries(opened.names).length ? (
              Object.entries(opened.names).map(([name, times], index) => (
                <View key={name} style={[styles.plist, index > 0 && styles.divided]}>
                  <Text style={styles.body}>{name}</Text>
                  <Text style={styles.plistNum}>{times}번</Text>
                </View>
              ))
            ) : null}
            <Text style={styles.small}>{opened.days.length ? `${opened.days.join(' · ')}에 했어요.` : '이번 주에 아직 안 했어요.'}</Text>
          </View>
        ) : null}
      </AppBottomSheet>

      <AppBottomSheet onClose={() => setAsking(false)} title="무엇이 궁금해요?" visible={asking}>
        <View style={styles.sheetBody}>
          <Ear on={asking} />
          <Text style={styles.small}>이렇게 물어보세요</Text>
          {ASKS.map((question) => (
            <Pressable key={question} accessibilityRole="button" onPress={() => { setAsking(false); onAsk(question); }} style={styles.askChip}>
              <Text style={styles.askText}>{question}</Text>
            </Pressable>
          ))}
          <Pressable accessibilityRole="button" onPress={() => { setAsking(false); onAsk(null); }} style={styles.askMore}>
            <Text style={styles.link}>직접 물어보기</Text>
            <CaretRightIcon color={colors.textPrimary} height={14} width={14} />
          </Pressable>
        </View>
      </AppBottomSheet>
    </View>
  );
}

const AnimatedPath = Animated.createAnimatedComponent(Path);
const AnimatedCircle = Animated.createAnimatedComponent(Circle);

// The measurements as one smooth line that draws itself from the left, the lilac fading in under it, and a dot at the newest.
function AreaLine({ values, on }: { values: number[]; on: boolean }) {
  const { colors } = useAppTheme();
  const draw = useOnce(on, 1300, 200);
  if (values.length < 2) return null;
  const width = 150;
  const height = 56;
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = high - low || 1;
  const pts = values.map((value, index) => [4 + (index / (values.length - 1)) * (width - 10), 10 + (1 - (value - low) / span) * (height - 24)]);
  // one smooth curve through the points (Catmull-Rom as cubic Béziers, as in the design), and its length for the drawing
  let line = `M${pts[0][0]},${pts[0][1]}`;
  let length = 0;
  for (let i = 1; i < pts.length; i++) {
    const [p0, p1, p2, p3] = [pts[Math.max(0, i - 2)], pts[i - 1], pts[i], pts[Math.min(pts.length - 1, i + 1)]];
    line += ` C${p1[0] + (p2[0] - p0[0]) / 6},${p1[1] + (p2[1] - p0[1]) / 6} ${p2[0] - (p3[0] - p1[0]) / 6},${p2[1] - (p3[1] - p1[1]) / 6} ${p2[0]},${p2[1]}`;
    length += Math.hypot(p2[0] - p1[0], p2[1] - p1[1]) * 1.08;
  }
  const last = pts[pts.length - 1];
  const area = `${line} L${last[0]},${height} L${pts[0][0]},${height} Z`;
  const fade = draw.interpolate({ inputRange: [0, 0.6, 1], outputRange: [0, 0, 1] });
  const dot = draw.interpolate({ inputRange: [0, 0.9, 1], outputRange: [0, 0, 1] });
  return (
    <Svg height={height} style={{ overflow: 'visible' }} width={width}>
      <Defs>
        <LinearGradient id="fade" x1="0" x2="0" y1="0" y2="1">
          <Stop offset="0" stopColor={colors.lilac} stopOpacity={0.6} />
          <Stop offset="1" stopColor={colors.lilac} stopOpacity={0} />
        </LinearGradient>
      </Defs>
      <AnimatedPath d={area} fill="url(#fade)" opacity={fade} />
      <AnimatedPath
        d={line}
        fill="none"
        stroke={colors.textPrimary}
        strokeDasharray={`${length} ${length}`}
        strokeDashoffset={draw.interpolate({ inputRange: [0, 1], outputRange: [length, 0] })}
        strokeLinecap="round"
        strokeLinejoin="round"
        strokeWidth={2.5}
      />
      <AnimatedCircle cx={last[0]} cy={last[1]} fill="#7B5CF0" opacity={dot.interpolate({ inputRange: [0, 1], outputRange: [0, 0.18] })} r={9} />
      <AnimatedCircle cx={last[0]} cy={last[1]} fill="#7B5CF0" opacity={dot} r={4.5} />
    </Svg>
  );
}

// The listening ear of the question sheet: seven bars breathing in turn (report.html .ear).
function Ear({ on }: { on: boolean }) {
  const { colors } = useAppTheme();
  const [wave] = useState(() => new Animated.Value(0));
  useEffect(() => {
    if (!on) return;
    const loop = Animated.loop(Animated.timing(wave, { duration: 1400, easing: Easing.linear, toValue: 1, useNativeDriver: false }));
    loop.start();
    return () => { loop.stop(); wave.setValue(0); };
  }, [on, wave]);
  return (
    <View accessibilityElementsHidden importantForAccessibility="no-hide-descendants" style={{ alignItems: 'center', flexDirection: 'row', gap: 5, height: 34, justifyContent: 'center' }}>
      {[0, 1, 2, 3, 4, 5, 6].map((index) => {
        const phase = index / 7;
        const height = wave.interpolate({
          inputRange: [0, phase, Math.min(1, phase + 0.25), Math.min(1, phase + 0.5), 1],
          outputRange: [8, 8, 28, 8, 8],
          extrapolate: 'clamp',
        });
        return <Animated.View key={index} style={{ backgroundColor: colors.lilac, borderRadius: 3, height, width: 5 }} />;
      })}
    </View>
  );
}

function createStyles({ colors }: AppTheme) {
  return {
    root: { backgroundColor: colors.background, flex: 1 },
    content: { gap: 16, paddingHorizontal: 24, width: '100%' },
    top: { alignItems: 'center', flexDirection: 'row', gap: 8, minHeight: 44 },
    back: { alignItems: 'center', backgroundColor: colors.surface, borderRadius: 22, height: 44, justifyContent: 'center', width: 44 },
    topTitle: { color: colors.textPrimary, flex: 1, fontFamily: fontFamilies.pretendardExtraBold, fontSize: 16, lineHeight: 22, textAlign: 'center' },
    week: { alignItems: 'center', backgroundColor: colors.surface, borderRadius: 999, justifyContent: 'center', minHeight: 36, paddingHorizontal: 14 },
    weekText: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardBold, fontSize: 13, lineHeight: 18 },
    hero: { gap: 8, paddingTop: 6 },
    line: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardBold, fontSize: 15, lineHeight: 22 },
    door: { alignItems: 'center', backgroundColor: colors.surface, borderRadius: 999, flexDirection: 'row', gap: 10, minHeight: 56, paddingLeft: 22, paddingRight: 18 },
    doorText: { color: colors.textPrimary, flex: 1, fontFamily: fontFamilies.pretendardBold, fontSize: 14.5, lineHeight: 20 },
    doorFacts: { color: colors.textSecondary, fontSize: 12.5, lineHeight: 18 },
    card: { backgroundColor: colors.surface, borderRadius: 28, gap: 14, overflow: 'hidden', padding: 22 },
    mapCard: { gap: 0, paddingBottom: 0, paddingHorizontal: 0 },
    cardHead: { gap: 14, paddingBottom: 18, paddingHorizontal: 22 },
    label: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardExtraBold, fontSize: 13, lineHeight: 18 },
    big: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardExtraBold, fontSize: 24, letterSpacing: -0.5, lineHeight: 30 },
    body: { color: colors.textPrimary, fontSize: 13.5, lineHeight: 20 },
    small: { color: colors.textSecondary, fontSize: 12.5, lineHeight: 18 },
    link: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardBold, fontSize: 13.5, lineHeight: 19 },
    divided: { borderTopColor: colors.border, borderTopWidth: 1, paddingTop: 16 },
    pnum: { alignItems: 'baseline', flexDirection: 'row', justifyContent: 'space-between' },
    pnumBig: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardExtraBold, fontSize: 17 },
    keptNum: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardExtraBold, fontSize: 15 },
    pbar: { backgroundColor: colors.surfaceMuted, borderRadius: 6, height: 12, marginTop: -6, overflow: 'hidden' },
    pbarFill: { backgroundColor: colors.textPrimary, borderRadius: 6, height: 12 },
    tipline: { alignItems: 'center', flexDirection: 'row', gap: 12, justifyContent: 'space-between' },
    tipText: { flex: 1 },
    mini: { alignItems: 'center', alignSelf: 'flex-start', backgroundColor: colors.surfaceMuted, borderRadius: 999, justifyContent: 'center', minHeight: 44, paddingHorizontal: 16 },
    miniText: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardBold, fontSize: 13, lineHeight: 18 },
    dotsBox: { borderTopColor: colors.border, borderTopWidth: 1, gap: 12, paddingTop: 16 },
    days: { flexDirection: 'row', justifyContent: 'space-between' },
    dayCol: { alignItems: 'center', gap: 5, width: 36 },
    day: { alignItems: 'center', borderRadius: 17, height: 34, justifyContent: 'center', width: 34 },
    dayKept: { backgroundColor: colors.textPrimary },
    dayOver: { borderColor: colors.lilac, borderWidth: 2 },
    dayNow: { backgroundColor: colors.surface, borderColor: '#7B5CF0', borderWidth: 2 },
    dayYet: { backgroundColor: colors.surfaceMuted },
    dayText: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardBold, fontSize: 12, lineHeight: 16 },
    dayKeptText: { color: colors.surface },
    dayYetText: { color: colors.textDisabled },
    dayNote: { color: colors.textSecondary, fontFamily: fontFamilies.pretendardMedium, fontSize: 11, height: 14, lineHeight: 14 },
    // the app's own suggestion: the lilac card, one black button
    next: { backgroundColor: colors.lilac },
    nextInk: { color: '#010101' },
    go: { alignItems: 'center', alignSelf: 'flex-start', backgroundColor: '#010101', borderRadius: 999, justifyContent: 'center', minHeight: 48, paddingHorizontal: 24 },
    goText: { color: '#FFFFFF', fontFamily: fontFamilies.pretendardExtraBold, fontSize: 14.5, lineHeight: 20 },
    // the points: the black card
    reward: { backgroundColor: colors.aiCard, gap: 16 },
    onAiMuted: { color: colors.onAi },
    pts: { color: colors.onAi, fontFamily: fontFamilies.pretendardExtraBold, fontSize: 36, letterSpacing: -0.7, lineHeight: 42 },
    tierRow: { alignItems: 'center', flexDirection: 'row', gap: 12, justifyContent: 'space-between' },
    tierPill: { backgroundColor: colors.onAi, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 6 },
    tierPillText: { color: colors.aiCard, fontFamily: fontFamilies.pretendardExtraBold, fontSize: 11.5, letterSpacing: 0.3, lineHeight: 15 },
    tierLeft: { color: colors.onAiMuted, fontSize: 13, lineHeight: 18 },
    tbar: { backgroundColor: colors.aiRaised, borderRadius: 5, height: 10, marginTop: -6, overflow: 'hidden' },
    tbarFill: { backgroundColor: colors.lilac, borderRadius: 5, height: 10 },
    from: { color: colors.onAiMuted, fontSize: 12.5, lineHeight: 18 },
    // the slow numbers
    chg: { alignItems: 'center', flexDirection: 'row', gap: 16, justifyContent: 'space-between' },
    chgText: { flex: 1, gap: 1 },
    chgValue: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardExtraBold, fontSize: 24, lineHeight: 32 },
    chgUnit: { fontFamily: fontFamilies.pretendardBold, fontSize: 13 },
    // the bar to ask about the week
    askbar: { alignItems: 'center', backgroundColor: colors.surface, borderRadius: 999, flexDirection: 'row', justifyContent: 'space-between', paddingLeft: 22, paddingRight: 6, paddingVertical: 6 },
    askbarText: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardMedium, fontSize: 14, lineHeight: 20 },
    mic: { alignItems: 'center', backgroundColor: colors.lilac, borderRadius: 22, height: 44, justifyContent: 'center', width: 44 },
    sheetBody: { gap: 12, paddingBottom: 8 },
    plist: { alignItems: 'center', flexDirection: 'row', justifyContent: 'space-between', minHeight: 30 },
    plistNum: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardExtraBold, fontSize: 14.5 },
    askChip: { backgroundColor: colors.surfaceMuted, borderRadius: 18, paddingHorizontal: 16, paddingVertical: 13 },
    askText: { color: colors.textPrimary, fontFamily: fontFamilies.pretendardMedium, fontSize: 14, lineHeight: 20 },
    askMore: { alignItems: 'center', alignSelf: 'flex-start', flexDirection: 'row', gap: 4, minHeight: 44 },
  } as const;
}
