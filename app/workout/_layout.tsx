import { Stack } from 'expo-router';
import { colors } from '@/theme';

export default function WorkoutLayout() {
  return (
    <Stack
      screenOptions={{
        headerShown: false,
        contentStyle: { backgroundColor: colors.bg },
        animation: 'fade',
      }}
    >
      <Stack.Screen name="index" />
      <Stack.Screen name="strength" />
      <Stack.Screen name="exercise" />
    </Stack>
  );
}
