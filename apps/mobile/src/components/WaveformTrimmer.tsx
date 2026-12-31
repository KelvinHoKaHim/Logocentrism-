import React from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { useTheme } from '@/theme/ThemeProvider';

/** Placeholder kept so older imports compile after emotion-clip endpoints were removed. */
export function WaveformTrimmer() {
  const { colors } = useTheme();
  return (
    <View style={[styles.box, { borderColor: colors.border }]}>
      <Text style={{ color: colors.mutedInk, fontSize: 12 }}>
        VoxCPM 2 uses a single reference WAV plus optional LoRA training instead of emotion clips.
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  box: { borderWidth: 1, borderRadius: 12, padding: 12, marginTop: 8 },
});
