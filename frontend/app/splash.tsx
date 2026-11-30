import { useEffect } from 'react';
import { useRouter } from 'expo-router';
import { View } from 'react-native';

import { ALoading } from '@/src/components/a/ALoading';
import { getPostLoginDestination } from '@/src/features/auth/postLoginDestination';
import { startDestination } from '@/src/features/auth/startDestination';
import { getSupabaseClient } from '@/src/lib/supabase';
import { WIDE } from '@/src/components/a/wide';
import { useThemedStyles, type AppTheme } from '@/src/theme';

const splashDuration = 3000;

export default function SplashScreen() {
  const styles = useThemedStyles(createStyles);
  const router = useRouter();

  useEffect(() => {
    let active = true;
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
  }, [router]);

  return (
    <View style={styles.root}>
      {/* Renewal A opens on its own loading look (a-loading.html), not the old white page with the word mark (11/30) */}
      <ALoading label="Auto-Fit 여는 중" />
    </View>
  );
}

function createStyles({ colors }: AppTheme) {
  return {
    root: {
      alignSelf: 'center',
      backgroundColor: colors.background,
      flex: 1,
      maxWidth: WIDE ? 412 : undefined,
      width: '100%',
    },
  } as const;
}
