import { useState } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, View } from 'react-native';
import { Button, Field, Message } from '../components/ui';
import { useApp } from '../state';
import { colors, type } from '../theme';

export function PasswordScreen() {
  const { changePassword, signOut } = useApp();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [again, setAgain] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (next.length < 8) return setError('Use at least 8 characters.');
    if (/^\d+$/.test(next)) return setError('The password cannot be only digits.');
    if (next !== again) return setError('The two new passwords do not match.');
    setBusy(true);
    setError(null);
    try {
      await changePassword(current, next);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Something went wrong. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={styles.page} keyboardShouldPersistTaps="handled">
        <Text style={type.title} accessibilityRole="header">Choose your own password</Text>
        <Text style={[type.body, { color: colors.inkSoft }]}>
          You signed in with a temporary password. Choose a new one to continue.
        </Text>
        {error ? <Message tone="error">{error}</Message> : null}
        <View style={{ gap: 16 }}>
          <Field label="Temporary password" value={current} onChangeText={setCurrent} secureTextEntry textContentType="password" />
          <Field
            label="New password" value={next} onChangeText={setNext} secureTextEntry textContentType="newPassword"
            hint="At least 8 characters, and not only digits."
          />
          <Field label="Repeat new password" value={again} onChangeText={setAgain} secureTextEntry textContentType="newPassword" />
          <Button label="Save password" onPress={() => void submit()} busy={busy} />
          <Button label="Sign out" variant="quiet" onPress={() => void signOut()} />
        </View>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({ page: { padding: 20, gap: 16, flexGrow: 1, justifyContent: 'center' } });
