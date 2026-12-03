import { useState } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, View } from 'react-native';
import { Button, Field, Message } from '../components/ui';
import { useApp } from '../state';
import { ApiError } from '../sync/types';
import { colors, type } from '../theme';

export function LoginScreen() {
  const { signIn, lastEmail } = useApp();
  const [email, setEmail] = useState(lastEmail);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!email.trim() || !password) {
      setError('Enter your email address and password.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const outcome = await signIn(email, password);
      if (outcome === 'not_staff') {
        setError('This app is for teachers. Parents can sign in on the school website.');
        setPassword('');
      }
    } catch (e) {
      setError(
        e instanceof ApiError && e.kind === 'network'
          ? 'Could not reach the school. Check the internet connection and try again.'
          : e instanceof Error ? e.message : 'Something went wrong. Try again.',
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={styles.page} keyboardShouldPersistTaps="handled">
        <Text style={type.title} accessibilityRole="header">Sign in</Text>
        <Text style={[type.body, { color: colors.inkSoft }]}>
          Use the email address and password the school office gave you.
        </Text>
        {error ? <Message tone="error">{error}</Message> : null}
        <View style={styles.form}>
          <Field
            label="Email address" value={email} onChangeText={setEmail}
            keyboardType="email-address" textContentType="username" autoComplete="email"
          />
          <Field
            label="Password" value={password} onChangeText={setPassword}
            secureTextEntry textContentType="password" autoComplete="current-password"
            onSubmitEditing={() => void submit()}
          />
          <Button label="Sign in" onPress={() => void submit()} busy={busy} />
        </View>
        <Text style={type.small}>Forgotten your password? Ask the school office to reset it.</Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  page: { padding: 20, gap: 16, flexGrow: 1, justifyContent: 'center' },
  form: { gap: 16 },
});
