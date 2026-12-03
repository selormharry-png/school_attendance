import type { ReactNode } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, TextInput, View, type TextInputProps } from 'react-native';
import { colors, TOUCH, type } from '../theme';

export function Button({
  label, onPress, variant = 'primary', busy = false, disabled = false,
}: {
  label: string;
  onPress: () => void;
  variant?: 'primary' | 'quiet' | 'danger';
  busy?: boolean;
  disabled?: boolean;
}) {
  const off = disabled || busy;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ disabled: off, busy }}
      onPress={onPress}
      disabled={off}
      style={({ pressed }) => [
        styles.button,
        variant === 'quiet' && styles.buttonQuiet,
        variant === 'danger' && styles.buttonDanger,
        off && styles.buttonOff,
        pressed && styles.buttonPressed,
      ]}
    >
      {busy ? (
        <ActivityIndicator color={variant === 'quiet' ? colors.ink : '#fff'} />
      ) : (
        <Text style={[styles.buttonText, variant === 'quiet' && { color: colors.ink }]}>{label}</Text>
      )}
    </Pressable>
  );
}

export function TextLink({ label, onPress }: { label: string; onPress: () => void }) {
  return (
    <Pressable accessibilityRole="link" onPress={onPress} style={styles.link} hitSlop={8}>
      <Text style={styles.linkText}>{label}</Text>
    </Pressable>
  );
}

export function Field({ label, hint, ...input }: { label: string; hint?: string } & TextInputProps) {
  return (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      <TextInput
        accessibilityLabel={label}
        placeholderTextColor={colors.inkSoft}
        style={styles.input}
        autoCapitalize="none"
        autoCorrect={false}
        {...input}
      />
      {hint ? <Text style={type.small}>{hint}</Text> : null}
    </View>
  );
}

export function Message({ tone, children }: { tone: 'error' | 'ok' | 'warn'; children: ReactNode }) {
  const palette = {
    error: { bg: colors.stampWash, bar: colors.stamp },
    ok: { bg: colors.tickWash, bar: colors.tick },
    warn: { bg: colors.amberWash, bar: colors.amber },
  }[tone];
  return (
    <View
      accessibilityRole={tone === 'error' ? 'alert' : undefined}
      style={[styles.message, { backgroundColor: palette.bg, borderLeftColor: palette.bar }]}
    >
      <Text style={type.body}>{children}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  button: {
    minHeight: TOUCH, paddingHorizontal: 20, borderRadius: 4, backgroundColor: colors.ink,
    borderWidth: 2, borderColor: colors.ink, alignItems: 'center', justifyContent: 'center',
  },
  buttonQuiet: { backgroundColor: 'transparent' },
  buttonDanger: { backgroundColor: colors.stamp, borderColor: colors.stamp },
  buttonOff: { opacity: 0.5 },
  buttonPressed: { opacity: 0.8 },
  buttonText: { color: '#fff', fontSize: 16, fontWeight: '700' },
  link: { minHeight: 44, justifyContent: 'center' },
  linkText: { color: colors.link, fontSize: 16, textDecorationLine: 'underline' },
  field: { gap: 4 },
  label: { ...type.body, fontWeight: '700' },
  input: {
    minHeight: TOUCH, paddingHorizontal: 12, fontSize: 16, color: colors.ink, backgroundColor: colors.sheet,
    borderWidth: 1.5, borderColor: colors.ruleStrong, borderRadius: 4,
  },
  message: { padding: 12, borderLeftWidth: 4, borderRadius: 2 },
});
