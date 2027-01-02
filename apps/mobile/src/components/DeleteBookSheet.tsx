import React from 'react';
import { Modal, Pressable, StyleSheet, Text, View } from 'react-native';

import { useTheme } from '@/theme/ThemeProvider';
import type { DeleteConfirmStep } from '@/utils/bookDelete';

interface DeleteBookSheetProps {
  step: DeleteConfirmStep;
  bookTitle: string;
  deleting: boolean;
  onContinue: () => void;
  onConfirm: () => void;
  onCancel: () => void;
}

export function DeleteBookSheet({
  step,
  bookTitle,
  deleting,
  onContinue,
  onConfirm,
  onCancel,
}: DeleteBookSheetProps) {
  const { colors } = useTheme();
  const visible = step === 'first' || step === 'second';
  const isFinal = step === 'second';

  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onCancel}>
      <View style={[styles.backdrop, { backgroundColor: colors.overlayBg }]}>
        <View style={[styles.card, { backgroundColor: colors.surface, borderColor: colors.border }]}>
          <Text style={[styles.title, { color: colors.primaryInk }]}>
            {isFinal ? 'Permanently delete this book?' : 'Delete this book?'}
          </Text>
          <Text style={[styles.body, { color: colors.mutedInk }]}>
            {isFinal
              ? `This cannot be undone. "${bookTitle}" and its stored files will be removed.`
              : `"${bookTitle}" will be removed from Library and Studio. You will be asked to confirm once more.`}
          </Text>
          <View style={styles.actions}>
            <Pressable
              onPress={onCancel}
              disabled={deleting}
              accessibilityRole="button"
              accessibilityLabel="Cancel delete"
              style={[styles.btn, { borderColor: colors.border, backgroundColor: colors.chipBg }]}
            >
              <Text style={[styles.btnText, { color: colors.primaryInk }]}>Cancel</Text>
            </Pressable>
            <Pressable
              onPress={isFinal ? onConfirm : onContinue}
              disabled={deleting}
              accessibilityRole="button"
              accessibilityLabel={
                isFinal ? 'Confirm permanent delete' : 'Continue to final delete confirmation'
              }
              style={[styles.btn, { backgroundColor: colors.danger, borderColor: colors.danger }]}
            >
              <Text style={[styles.btnText, { color: '#FFFFFF' }]}>
                {deleting ? 'Deleting…' : isFinal ? 'Delete book' : 'Continue'}
              </Text>
            </Pressable>
          </View>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 24,
  },
  card: {
    width: '100%',
    maxWidth: 420,
    borderWidth: 1,
    borderRadius: 18,
    padding: 18,
    gap: 12,
  },
  title: { fontSize: 18, fontWeight: '700' },
  body: { fontSize: 14, lineHeight: 20 },
  actions: { flexDirection: 'row', justifyContent: 'flex-end', gap: 10, marginTop: 6 },
  btn: {
    borderWidth: 1,
    borderRadius: 999,
    paddingHorizontal: 14,
    paddingVertical: 9,
  },
  btnText: { fontSize: 13, fontWeight: '700' },
});
