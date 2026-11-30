import { useEffect, useMemo, useState } from 'react';
import { AccessibilityInfo, Animated, Easing, Image, StyleSheet, View, type ImageSourcePropType } from 'react-native';
import Svg, { Defs, LinearGradient, Rect, Stop } from 'react-native-svg';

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

export function BodyModel({ gender, parts }: { gender: BodyGender; parts: BodyPart[] }) {
  const { colors } = useAppTheme();
  const [width, setWidth] = useState(0);
  const height = (width * PIC_H) / PIC_W;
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
    const scale = Math.max(1, Math.min((height * 0.78) / (y1 - y0 || 1), (width * 0.78) / (x1 - x0 || 1), 2.2));
    return { scale, x: -scale * ((x0 + x1) / 2 - width / 2), y: -scale * ((y0 + y1) / 2 - height / 2) };
  }, [gender, height, shown, width]);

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
      style={[styles.card, { height: height || undefined }]}
    >
      {width ? (
        <>
          <Animated.View
            style={{
              height,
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
          <Animated.View style={[styles.labels, { opacity: labels }]}>
            <Text style={[styles.caption, { color: colors.textSecondary }]}>오늘 운동한 부위</Text>
            <View style={styles.chips}>
              {names.map((name) => (
                <View key={name} style={[styles.chip, { backgroundColor: colors.lilac }]}>
                  <Text style={[styles.chipText, { color: colors.lilacInk }]}>{name}</Text>
                </View>
              ))}
            </View>
          </Animated.View>
        </>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  card: { aspectRatio: PIC_W / PIC_H, backgroundColor: '#C3C2C4', borderRadius: 24, overflow: 'hidden' },
  reveal: { left: 0, overflow: 'hidden', position: 'absolute', top: 0 },
  layer: { left: 0, position: 'absolute', top: 0 },
  band: { height: BAND, left: 0, position: 'absolute' },
  labels: { bottom: 14, gap: 6, left: 16, position: 'absolute' },
  caption: { fontFamily: fontFamilies.pretendardMedium, fontSize: 12, lineHeight: 16 },
  chips: { flexDirection: 'row', gap: 6 },
  chip: { borderRadius: 14, paddingHorizontal: 12, paddingVertical: 5 },
  chipText: { fontFamily: fontFamilies.pretendardBold, fontSize: 13, lineHeight: 18 },
});
