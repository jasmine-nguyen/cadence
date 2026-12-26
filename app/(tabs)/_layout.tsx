import React from 'react';
import { Tabs } from 'expo-router';
import { PlatformPressable } from 'expo-router/react-navigation';
import { Sun, ClipboardList, BarChart3, AlignLeft, Settings } from '@/components/icons';
import { colors } from '@/theme';

/** Main tab navigator: Today · Plan · Activities · Insights · Settings. */
export default function TabsLayout() {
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
