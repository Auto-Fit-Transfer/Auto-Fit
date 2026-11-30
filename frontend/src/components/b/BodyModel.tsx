import { useEffect, useMemo, useState } from 'react';
import { AccessibilityInfo, Animated, Easing, Image, Pressable, StyleSheet, View, type ImageSourcePropType } from 'react-native';
import Svg, { Defs, LinearGradient, Path, Rect, Stop } from 'react-native-svg';

import { Text } from '@/src/components/common';
import { BODY_PARTS, PART_NAMES, type BodyGender, type BodyPart } from '@/src/features/b/bodyParts';
import { fontFamilies, useAppTheme } from '@/src/theme';

// Renewal B's muscle model on the workout result (exercise.src.html #vDone): a band passes down the body and the
// parts trained today colour in, then the view moves to them. The parts come from the server's body_regions of the
// moves that were done; nothing is shown when no move carries them. Pictures: assets/images/body (made 11/30,
// Desktop/AutoFit/B안_근육모형/make_layers.py): a grey figure a gender and one see-through layer a part.

const PICTURES: Record<BodyGender, { base: ImageSourcePropType } & Record<BodyPart, ImageSourcePropType>> = {
  male: {
    base: require('@/assets/images/body/male-base.jpg'),
    core: require('@/assets/images/body/male-core.png'),
    upper: require('@/assets/images/body/male-upper.png'),
    lower: require('@/assets/images/body/male-lower.png'),
  },
  female: {
    base: require('@/assets/images/body/female-base.jpg'),
    core: require('@/assets/images/body/female-core.png'),
    upper: require('@/assets/images/body/female-upper.png'),
    lower: require('@/assets/images/body/female-lower.png'),
  },
};
// Where each part lies in the 1040x960 pictures (make_layers.py boxes.json).
const PIC_W = 1040;
const PIC_H = 960;
const BOXES: Record<BodyGender, Record<BodyPart, [number, number, number, number]>> = {
  male: { core: [437, 243, 603, 377], upper: [359, 162, 680, 422], lower: [414, 476, 624, 812] },
  female: { core: [452, 278, 588, 378], upper: [363, 160, 674, 421], lower: [421, 442, 618, 852] },
};
const ORDER = BODY_PARTS;
const BAND = 56;

// fill: the frame's height when the model is the screen's hero (the design's result), the picture then covers it
// from the middle and the caption is left to the screen; without it, a card as wide as the picture.
export function BodyModel({ gender, parts, fill }: { gender: BodyGender; parts: BodyPart[]; fill?: number }) {
  const { colors } = useAppTheme();
  const [frameW, setWidth] = useState(0);
  const height = fill ?? (frameW * PIC_H) / PIC_W;
  const width = fill ? Math.max(frameW, (fill * PIC_W) / PIC_H) : frameW;
  const frameH = fill ?? height;
  const [reveal] = useState(() => new Animated.Value(0));
  const [zoom] = useState(() => new Animated.Value(0));
  const [labels] = useState(() => new Animated.Value(0));
  const key = ORDER.filter((part) => parts.includes(part)).join();

  // The view moves so the trained parts fill most of the card; with the whole body trained it barely moves.
  const shown = useMemo(() => (key ? (key.split(',') as BodyPart[]) : []), [key]);
  const camera = useMemo(() => {
    const k = width / PIC_W;
    const boxes = shown.map((part) => BOXES[gender][part]);
    const x0 = Math.min(...boxes.map((b) => b[0])) * k;
    const y0 = Math.min(...boxes.map((b) => b[1])) * k;
    const x1 = Math.max(...boxes.map((b) => b[2])) * k;
    const y1 = Math.max(...boxes.map((b) => b[3])) * k;
    const scale = Math.max(1, Math.min((frameH * 0.78) / (y1 - y0 || 1), (frameW * 0.78) / (x1 - x0 || 1), 2.2));
    return { scale, x: -scale * ((x0 + x1) / 2 - width / 2), y: -scale * ((y0 + y1) / 2 - height / 2) };
  }, [frameH, frameW, gender, height, shown, width]);

  useEffect(() => {
    if (!width) return;
    let cancelled = false;
    reveal.setValue(0); zoom.setValue(0); labels.setValue(0);
    void AccessibilityInfo.isReduceMotionEnabled().then((still) => {
      if (cancelled) return;
      if (still) { reveal.setValue(1); zoom.setValue(1); labels.setValue(1); return; }
      Animated.sequence([
        Animated.delay(450),
        Animated.timing(reveal, { duration: 1100, easing: Easing.inOut(Easing.quad), toValue: 1, useNativeDriver: false }),
        Animated.delay(250),
        Animated.timing(zoom, { duration: 900, easing: Easing.inOut(Easing.cubic), toValue: 1, useNativeDriver: false }),
        Animated.timing(labels, { duration: 300, toValue: 1, useNativeDriver: false }),
      ]).start();
    });
    return () => { cancelled = true; };
  }, [key, labels, reveal, width, zoom]);

  const pic = PICTURES[gender];
  const revealHeight = reveal.interpolate({ inputRange: [0, 1], outputRange: [0, height] });
  const bandTop = reveal.interpolate({ inputRange: [0, 1], outputRange: [-BAND, height] });
  const bandOpacity = reveal.interpolate({ inputRange: [0, 0.02, 0.95, 1], outputRange: [0, 1, 1, 0] });
  const names = shown.map((part) => PART_NAMES[part]);

  return (
    <View
      accessibilityLabel={`오늘 운동한 부위 ${names.join(', ')}에 색이 칠해진 근육 모형`}
      accessible
      onLayout={(event) => setWidth(event.nativeEvent.layout.width)}
      style={fill ? [styles.fill, { height: fill }] : [styles.card, { height: height || undefined }]}
    >
      {frameW ? (
        <>
          <Animated.View
            style={{
              height,
              marginLeft: (frameW - width) / 2,
              transform: [
                { translateX: zoom.interpolate({ inputRange: [0, 1], outputRange: [0, camera.x] }) },
                { translateY: zoom.interpolate({ inputRange: [0, 1], outputRange: [0, camera.y] }) },
                { scale: zoom.interpolate({ inputRange: [0, 1], outputRange: [1, camera.scale] }) },
              ],
              width,
            }}
          >
            <Image source={pic.base} style={{ height, width }} />
            <Animated.View style={[styles.reveal, { height: revealHeight, width }]}>
              {shown.map((part) => (
                <Image key={part} source={pic[part]} style={[styles.layer, { height, width }]} />
              ))}
            </Animated.View>
            <Animated.View pointerEvents="none" style={[styles.band, { opacity: bandOpacity, top: bandTop, width }]}>
              <Svg height={BAND} width={width}>
                <Defs>
                  <LinearGradient id="band" x1="0" x2="0" y1="0" y2="1">
                    <Stop offset="0" stopColor={colors.lilac} stopOpacity={0} />
                    <Stop offset="1" stopColor={colors.lilac} stopOpacity={0.8} />
                  </LinearGradient>
                </Defs>
                <Rect fill="url(#band)" height={BAND} width={width} />
              </Svg>
            </Animated.View>
          </Animated.View>
          {fill ? null : <Animated.View style={[styles.labels, { opacity: labels }]}>
            <Text style={[styles.caption, { color: colors.textSecondary }]}>오늘 운동한 부위</Text>
            <View style={styles.chips}>
              {names.map((name) => (
                <View key={name} style={[styles.chip, { backgroundColor: colors.lilac }]}>
                  <Text style={[styles.chipText, { color: colors.lilacInk }]}>{name}</Text>
                </View>
              ))}
            </View>
          </Animated.View>}
        </>
      ) : null}
    </View>
  );
}

// The report's week (report.html "잘한 것"): the same figure, the band passes down once and the week's parts colour in —
// the most trained one fully, the others lighter — with a tag a part (most: black, none yet: a lilac ring) that opens its moves.
// The map's ground is the grey the pictures fade into at both sides, top to bottom in 15 bands (make_layers.py prints
// it): plain views, since an svg gradient drew a few shades lighter than the picture on the web and left an edge.
const STUDIO: Record<BodyGender, string[]> = {
  male: 'E2 E3 E3 E3 E3 E3 E4 E4 E4 E4 E3 E2 E2 E8 EB'.split(' ').map((v) => `#${v}${v}${v}`),
  female: 'E6 E6 E6 E6 E7 E6 E7 E7 E6 E6 E7 E7 E7 E8 EA'.split(' ').map((v) => `#${v}${v}${v}`),
};
const MAP_H = 300;
const TAG_SPOTS: Record<BodyPart, { side: 'left' | 'right'; top: string }> = {
  upper: { side: 'left', top: '20%' },
  core: { side: 'right', top: '38%' },
  lower: { side: 'left', top: '62%' },
};

export function WeekBodyMap({ gender, times, onPart }: { gender: BodyGender; times: Record<BodyPart, number>; onPart: (part: BodyPart) => void }) {
  const { colors } = useAppTheme();
  const [width, setWidth] = useState(0);
  const [reveal] = useState(() => new Animated.Value(0));
  const [tags] = useState(() => new Animated.Value(0));
  const most = ORDER.reduce<BodyPart | null>((best, part) => (times[part] > 0 && (!best || times[part] > times[best]) ? part : best), null);
  const figW = (MAP_H * PIC_W) / PIC_H;

  useEffect(() => {
    if (!width) return;
    let cancelled = false;
    reveal.setValue(0); tags.setValue(0);
    void AccessibilityInfo.isReduceMotionEnabled().then((still) => {
      if (cancelled) return;
      if (still) { reveal.setValue(1); tags.setValue(1); return; }
      Animated.sequence([
        Animated.delay(150),
        Animated.timing(reveal, { duration: 1300, easing: Easing.bezier(0.6, 0, 0.2, 1), toValue: 1, useNativeDriver: false }),
        Animated.timing(tags, { duration: 700, easing: Easing.out(Easing.cubic), toValue: 1, useNativeDriver: false }),
      ]).start();
    });
    return () => { cancelled = true; };
  }, [reveal, tags, width]);

  const pic = PICTURES[gender];
  return (
    <View onLayout={(event) => setWidth(event.nativeEvent.layout.width)} style={styles.map}>
      <View style={StyleSheet.absoluteFill}>
        {STUDIO[gender].map((color, index) => <View key={index} style={{ backgroundColor: color, flex: 1 }} />)}
      </View>
      {width ? (
        <>
          <View style={[styles.figure, { left: (width - figW) / 2, width: figW }]}>
            <Image source={pic.base} style={{ height: MAP_H, width: figW }} />
            <Animated.View style={[styles.reveal, { height: reveal.interpolate({ inputRange: [0, 1], outputRange: [0, MAP_H] }), width: figW }]}>
              {ORDER.filter((part) => times[part] > 0).map((part) => (
                <Image key={part} source={pic[part]} style={[styles.layer, { height: MAP_H, opacity: part === most ? 1 : 0.7, width: figW }]} />
              ))}
            </Animated.View>
          </View>
          <Animated.View
            pointerEvents="none"
            style={[styles.band, {
              opacity: reveal.interpolate({ inputRange: [0, 0.02, 0.92, 1], outputRange: [0, 1, 1, 0] }),
              top: reveal.interpolate({ inputRange: [0, 1], outputRange: [-BAND, MAP_H] }),
              width,
            }]}
          >
            <Svg height={BAND} width={width}>
              <Defs>
                <LinearGradient id="wband" x1="0" x2="0" y1="0" y2="1">
                  <Stop offset="0" stopColor={colors.lilac} stopOpacity={0} />
                  <Stop offset="1" stopColor={colors.lilac} stopOpacity={0.75} />
                </LinearGradient>
              </Defs>
              <Rect fill="url(#wband)" height={BAND} width={width} />
            </Svg>
          </Animated.View>
          {ORDER.map((part, index) => {
            const spot = TAG_SPOTS[part];
            const shown = tags.interpolate({ inputRange: [index / 4, index / 4 + 0.5], outputRange: [0, 1], extrapolate: 'clamp' });
            const kind = part === most ? 'most' : times[part] === 0 ? 'none' : 'some';
            return (
              <Animated.View key={part} style={[styles.tagSpot, { [spot.side]: 22, top: spot.top as `${number}%`, opacity: shown, transform: [{ translateY: shown.interpolate({ inputRange: [0, 1], outputRange: [6, 0] }) }] }]}>
                <Pressable
                  accessibilityLabel={`${PART_NAMES[part]} ${times[part]}번, 자세히 보기`}
                  accessibilityRole="button"
                  onPress={() => onPart(part)}
                  style={[styles.tag, kind === 'most' && { backgroundColor: colors.aiCard }, kind === 'none' && styles.tagNone]}
                >
                  <Text style={[styles.tagText, kind === 'most' && { color: colors.onAi }]}>
                    {PART_NAMES[part]} <Text style={[styles.tagNum, kind === 'most' && { color: colors.onAi }]}>{times[part]}번</Text>
                  </Text>
                  <Svg height={12} viewBox="0 0 24 24" width={12}>
                    <Path d="M6 9l6 6 6-6" fill="none" stroke={kind === 'most' ? colors.onAi : '#010101'} strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.4} />
                  </Svg>
                </Pressable>
              </Animated.View>
            );
          })}
        </>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  map: { height: MAP_H, overflow: 'hidden' },
  figure: { height: MAP_H, position: 'absolute', top: 0 },
  tagSpot: { position: 'absolute' },
  tag: { alignItems: 'center', backgroundColor: '#FFFFFF', borderRadius: 999, flexDirection: 'row', gap: 5, minHeight: 36, paddingHorizontal: 13 },
  tagNone: { borderColor: '#7B5CF0', borderWidth: 2 },
  tagText: { color: '#010101', fontFamily: fontFamilies.pretendardMedium, fontSize: 12, lineHeight: 16 },
  tagNum: { color: '#010101', fontFamily: fontFamilies.pretendardExtraBold, fontSize: 14 },
  card: { aspectRatio: PIC_W / PIC_H, backgroundColor: '#E4E4E4', borderRadius: 24, overflow: 'hidden' },
  fill: { backgroundColor: '#E4E4E4', overflow: 'hidden' },
  reveal: { left: 0, overflow: 'hidden', position: 'absolute', top: 0 },
  layer: { left: 0, position: 'absolute', top: 0 },
  band: { height: BAND, left: 0, position: 'absolute' },
  labels: { bottom: 14, gap: 6, left: 16, position: 'absolute' },
  caption: { fontFamily: fontFamilies.pretendardMedium, fontSize: 12, lineHeight: 16 },
  chips: { flexDirection: 'row', gap: 6 },
  chip: { borderRadius: 14, paddingHorizontal: 12, paddingVertical: 5 },
  chipText: { fontFamily: fontFamilies.pretendardBold, fontSize: 14, lineHeight: 19 },
});
