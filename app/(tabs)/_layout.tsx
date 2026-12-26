import React from 'react';
import { Tabs } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useWideScreen } from '@/components';
import { Sun, ClipboardList, BarChart3, AlignLeft, Settings } from '@/components/icons';
import { colors } from '@/theme';

/** An icon over its label sits this much low in its own row (navigator padding), so centring lifts it back. */
const STACKED_LABEL_OFFSET = 3;

/** Main tab navigator: Today · Plan · Activities · Insights · Settings. */
export default function TabsLayout() {
  const { bottom } = useSafeAreaInsets();
  const wide = useWideScreen(); // labels beside the icons, already centred in their row
  // The navigator puts the whole bottom inset under the icons, leaving them high in the bar: share it above and below.
  const paddingTop = Math.max(0, bottom / 2 - (wide ? 0 : STACKED_LABEL_OFFSET));
  return (
    <Tabs
      // The iPhone Duo's outer screen reports side insets (its clock badge's column, at the top),
      // which squeezed the tab labels ("Activiti…"). The bar sits at the bottom, clear of the badge.
      safeAreaInsets={{ left: 0, right: 0 }}
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: colors.accentCyan,
        tabBarInactiveTintColor: colors.textMuted,
        tabBarStyle: {
          backgroundColor: colors.bgElevated,
          borderTopColor: colors.stroke,
          borderTopWidth: 1,
          paddingTop,
          paddingBottom: bottom - paddingTop,
        },
        tabBarLabelStyle: { fontSize: 11, fontWeight: '600' },
        sceneStyle: { backgroundColor: colors.bg },
        // Tabs don't animate by default; cross-fade so switching doesn't snap.
        animation: 'fade',
      }}
    >
      <Tabs.Screen
        name="index"
        options={{
          title: 'Today',
          tabBarIcon: ({ color }) => <Sun size={23} color={color} strokeWidth={1.8} />,
        }}
      />
      <Tabs.Screen
        name="plan"
        options={{
          title: 'Plan',
          tabBarIcon: ({ color }) => <ClipboardList size={23} color={color} strokeWidth={1.8} />,
        }}
      />
      <Tabs.Screen
        name="activities"
        options={{
          title: 'Activities',
          tabBarIcon: ({ color }) => <BarChart3 size={23} color={color} strokeWidth={1.8} />,
        }}
      />
      <Tabs.Screen
        name="insights"
        options={{
          title: 'Insights',
          tabBarIcon: ({ color }) => <AlignLeft size={23} color={color} strokeWidth={1.8} />,
        }}
      />
      <Tabs.Screen
        name="settings"
        options={{
          title: 'Settings',
          tabBarIcon: ({ color }) => <Settings size={23} color={color} strokeWidth={1.8} />,
        }}
      />
    </Tabs>
  );
}
