import { useEffect, useState } from 'react';
import { useRouter } from 'expo-router';
import { AccessibilityInfo, Animated, Easing, View } from 'react-native';

import AutofitWordmark from '@/assets/icons/autofit-wordmark.svg';
import AutofitWordmarkDark from '@/assets/icons/autofit-wordmark-dark.svg';
import { getPostLoginDestination } from '@/src/features/auth/postLoginDestination';
import { startDestination } from '@/src/features/auth/startDestination';
import { getSupabaseClient } from '@/src/lib/supabase';
import { useAppTheme, useThemedStyles, type AppTheme } from '@/src/theme';
import { WIDE } from '@/src/components/a/wide';

const splashDuration = 3000;

export default function SplashScreen() {
  const { isDark } = useAppTheme();
  const styles = useThemedStyles(createStyles);
  const router = useRouter();
  const Wordmark = isDark ? AutofitWordmarkDark : AutofitWordmark;
  // b-loading.html: the name and one lilac line that fills while the app opens, nothing else
  const [fill] = useState(() => new Animated.Value(0));

  useEffect(() => {
    let active = true;
    void AccessibilityInfo.isReduceMotionEnabled().then((still) => {
      if (still) fill.setValue(1);
      else Animated.timing(fill, { duration: splashDuration, easing: Easing.out(Easing.quad), toValue: 1, useNativeDriver: false }).start();
    });
    const shown = new Promise((resolve) => setTimeout(resolve, splashDuration));
    void Promise.all([
      startDestination(() => getSupabaseClient().auth.getSession(), getPostLoginDestination),
      shown,
    ]).then(([destination]) => {
      if (active) router.replace(destination);
    });
    return () => {
      active = false;
    };
  }, [fill, router]);

  return (
    <View style={styles.root}>
      <Wordmark accessibilityLabel="autofit" height={41} width={151} />
      <View accessibilityLabel="여는 중" style={styles.track}>
        <Animated.View style={[styles.fill, { width: fill.interpolate({ inputRange: [0, 1], outputRange: ['0%', '100%'] }) }]} />
      </View>
    </View>
  );
}

function createStyles({ colors }: AppTheme) {
  return {
    root: {
      alignItems: 'center',
      alignSelf: 'center',
      backgroundColor: colors.background,
      gap: 18,
      flex: 1,
      justifyContent: 'center',
      maxWidth: WIDE ? 412 : undefined,
      width: '100%',
    },
    track: { backgroundColor: colors.surfaceMuted, borderRadius: 2, height: 4, overflow: 'hidden', width: 120 },
    fill: { backgroundColor: colors.lilac, height: '100%' },
  } as const;
}
