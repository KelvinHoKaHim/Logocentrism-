import React, { useEffect, useRef } from 'react';
import { Animated, StyleSheet, Text, View } from 'react-native';

import { useTheme } from '@/theme/ThemeProvider';
import type { BookProgressDisplay } from '@/utils/bookProgress';

export function JobProgressMeter({ display }: { display: BookProgressDisplay }) {
  const { colors } = useTheme();
  const slide = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    if (!display.indeterminate) {
      slide.setValue(0);
      return;
    }
    const animation = Animated.loop(
      Animated.sequence([
        Animated.timing(slide, {
          toValue: 1,
          duration: 1100,
          useNativeDriver: false,
        }),
        Animated.timing(slide, {
          toValue: 0,
          duration: 1100,
          useNativeDriver: false,
        }),
      ]),
    );
    animation.start();
    return () => {
      animation.stop();
    };
  }, [display.indeterminate, slide]);

  const fillWidth = display.indeterminate
    ? slide.interpolate({
        inputRange: [0, 1],
        outputRange: ['18%', '72%'],
      })
    : `${Math.round(display.ratio * 100)}%`;

  return (
    <View style={styles.wrap}>
      <View style={styles.metaRow}>
        <Text style={[styles.percent, { color: colors.primaryInk }]}>{display.percentLabel}</Text>
        <Text style={[styles.eta, { color: colors.mutedInk }]}>{display.etaText}</Text>
      </View>
      <View
        style={[styles.track, { backgroundColor: colors.chipBg, borderColor: colors.border }]}
        accessibilityRole="progressbar"
        accessibilityLabel={`${display.percentLabel}. ${display.etaText}`}
      >
        <Animated.View
          style={[
            styles.fill,
            {
              backgroundColor: colors.brandAccent,
              width: fillWidth,
            },
          ]}
        />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: {
    marginTop: 10,
    gap: 6,
  },
  metaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
  },
  percent: {
    fontSize: 13,
    fontWeight: '700',
  },
  eta: {
    fontSize: 12,
    fontWeight: '600',
    flexShrink: 1,
    textAlign: 'right',
  },
  track: {
    height: 12,
    borderRadius: 999,
    overflow: 'hidden',
    borderWidth: 1,
  },
  fill: {
    height: '100%',
    borderRadius: 999,
  },
});
