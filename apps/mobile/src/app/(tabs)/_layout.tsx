import { Ionicons } from '@expo/vector-icons';
import { Tabs } from 'expo-router';
import React from 'react';
import { StyleSheet, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { MiniPlayer } from '@/components/MiniPlayer';
import { useTheme } from '@/theme/ThemeProvider';

export default function TabsLayout() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const bottomOffset = Math.max(12, insets.bottom);

  return (
    <View style={[styles.root, { backgroundColor: colors.canvas }]}>
      <Tabs
        screenOptions={{
          headerShown: false,
          tabBarActiveTintColor: colors.brandAccent,
          tabBarInactiveTintColor: colors.mutedInk,
          tabBarStyle: {
            position: 'absolute',
            left: 16,
            right: 16,
            bottom: bottomOffset,
            height: 62,
            borderRadius: 24,
            backgroundColor: colors.surface,
            borderTopWidth: 0,
            borderWidth: 1,
            borderColor: colors.border,
            paddingTop: 6,
            paddingBottom: 6,
            shadowColor: colors.primaryInk,
            shadowOffset: { width: 0, height: 8 },
            shadowOpacity: 0.08,
            shadowRadius: 18,
            elevation: 8,
          },
          tabBarLabelStyle: {
            fontSize: 11,
            fontWeight: '600',
          },
        }}
      >
        <Tabs.Screen
          name="voices"
          options={{
            title: 'Voices',
            tabBarIcon: ({ color, size }) => (
              <Ionicons
                name="mic-outline"
                size={size}
                color={typeof color === 'string' ? color : colors.mutedInk}
              />
            ),
          }}
        />
        <Tabs.Screen
          name="studio"
          options={{
            title: 'Studio',
            tabBarIcon: ({ color, size }) => (
              <Ionicons
                name="sparkles-outline"
                size={size}
                color={typeof color === 'string' ? color : colors.mutedInk}
              />
            ),
          }}
        />
        <Tabs.Screen
          name="library"
          options={{
            title: 'Library',
            tabBarIcon: ({ color, size }) => (
              <Ionicons
                name="library-outline"
                size={size}
                color={typeof color === 'string' ? color : colors.mutedInk}
              />
            ),
          }}
        />
      </Tabs>

      <View style={[styles.miniPlayerSlot, { bottom: bottomOffset + 66 }]} pointerEvents="box-none">
        <MiniPlayer />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
  },
  miniPlayerSlot: {
    position: 'absolute',
    left: 0,
    right: 0,
  },
});
