import React from 'react';
import { Tabs } from 'expo-router';
import { PlatformPressable } from 'expo-router/react-navigation';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useWideScreen } from '@/components/Screen';
import { Sun, ClipboardList, BarChart3, AlignLeft, Settings } from '@/components/icons';
import { colors } from '@/theme';

// How much of the bottom inset (34 pt on Face ID iPhones) the bar gives up. Any more and the
// centred labels would sit on the home indicator.
const BOTTOM_INSET_TRIM = 16;

/** Main tab navigator: Today · Plan · Activities · Insights · Settings. */
export default function TabsLayout() {
  const { bottom } = useSafeAreaInsets();
  // The wide screen's bar is already short (labels beside icons), so it keeps the whole inset.
  const wide = useWideScreen();
  const barBottomInset = wide ? bottom : Math.max(bottom - BOTTOM_INSET_TRIM, 0);

  return (
    <Tabs
      // The iPhone Duo's outer screen reports side insets (its clock badge's column, at the top),
      // which squeezed the tab labels ("Activiti…"). The bar sits at the bottom, clear of the badge.
      safeAreaInsets={{ left: 0, right: 0, bottom: barBottomInset }}
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: colors.accentCyan,
        tabBarInactiveTintColor: colors.textMuted,
        tabBarStyle: {
          backgroundColor: colors.bgElevated,
          borderTopColor: colors.stroke,
          borderTopWidth: 1,
          // The navigator keeps the buttons above the bottom inset, high in the bar: let them fill it, centred below.
          paddingBottom: 0,
        },
        // The navigator's own button, with its icon and label centred instead of at the top.
        tabBarButton: (props) => <PlatformPressable {...props} style={[props.style, { justifyContent: 'center' }]} />,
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
