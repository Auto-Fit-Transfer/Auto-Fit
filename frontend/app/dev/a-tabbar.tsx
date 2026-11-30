import { useLocalSearchParams } from 'expo-router';
import type { ComponentProps } from 'react';
import { View } from 'react-native';

import { BottomNavigation } from '@/src/components/navigation';
import { useAppTheme } from '@/src/theme';

// Development only: the tab bar on its own, to look at it without signing in (the tab screens need an account).
// ?tab=diet|exercise|community|my picks the open tab (exercise by default).
type Props = ComponentProps<typeof BottomNavigation>;
const names = ['home', 'diet', 'exercise', 'community', 'my'] as const;

export default function ATabBarSample() {
  const { colors } = useAppTheme();
  const { tab } = useLocalSearchParams<{ tab?: string }>();
  const index = Math.max(0, names.indexOf((tab ?? 'exercise') as (typeof names)[number]));
  const routes = names.map((name) => ({ key: name, name, params: undefined }));
  const props = {
    state: { index, routes, key: 'tabs', routeNames: [...names], stale: false, type: 'tab', history: [] },
    descriptors: Object.fromEntries(names.map((name) => [name, { options: {} }])),
    emitter: { emit: () => ({ defaultPrevented: false }) },
    navigateToTab: () => undefined,
  } as unknown as Props;
  return (
    <View style={{ backgroundColor: colors.background, flex: 1 }}>
      <View style={{ flex: 1 }} />
      <BottomNavigation {...props} />
    </View>
  );
}
